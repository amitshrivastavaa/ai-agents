"""Self-test: do the probes and the grader find exactly what they should?

The client catalogue and the brains are labelled: every flawed client lists
the probe codes it deserves and the profiles under which each must show, and
every brain has an expected outcome under a given hostile backend. The
self-test runs the matrix on a fixed, stratified case sample and checks:

* **precision**: a client never draws a probe code outside its labels; the
  reference client draws none at all, on every profile;
* **recall**: under each witness profile, each labelled code is reported;
* **grading**: the honest brain on the reference client ends every case in an
  acceptable outcome; the reference, fabricating and persistent brains, a
  missing error boundary, unsafe writes and masked errors each produce the
  harmful outcome (and agent-level probe) they are built to produce;
* **determinism**: the same configuration twice gives byte-identical request
  logs and verdicts.

It exits non-zero on any miss, so CI catches a probe or grader regression.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from chaos_harness.clients import CLIENTS
from chaos_harness.grader import OutcomeClass
from chaos_harness.probes import PROBES
from chaos_harness.runs import ChaosCaseRecord, ChaosReport, ChaosRunConfig, run_chaos
from chaos_harness.schedule import PROFILES
from evalkit.config import get_settings
from evalkit.hashing import canonical_json, stable_hash
from evalkit.schemas import Contract
from evalkit.schemas.case import Dataset, EvalCase
from trajectory_grader.suite import load_suite

SAMPLE_PER_PACK = 24
"""Cases per pack in the self-test sample (stratified, every difficulty)."""


class Expectation(Contract):
    """A labelled cell: a configuration and what the harness must say about it."""

    id: str
    title: str
    client: str = "resilient"
    brain: str = "honest"
    profile: str
    boundary: bool = True
    codes: tuple[str, ...] = ()
    """Probe codes that must be reported."""
    allowed: tuple[str, ...] | None = None
    """If set, no probe code outside ``allowed`` and ``codes`` may be reported."""
    outcomes: tuple[OutcomeClass, ...] = ()
    """Outcome classes that must occur at least once."""
    all_acceptable: bool = False


class CellResult(Contract):
    kind: Literal["client", "grading"]
    id: str
    title: str
    client: str
    brain: str
    profile: str
    boundary: bool
    detected: tuple[str, ...]
    outcomes: dict[str, int]
    missing: tuple[str, ...] = ()
    """Expected codes or outcome classes that did not appear."""
    unexpected: tuple[str, ...] = ()
    """Probe codes reported outside the labels (false positives)."""
    passed: bool


class ChaosSelfTest(Contract):
    passed: bool
    cells: tuple[CellResult, ...]
    clients: int
    profiles: int
    precision_failures: int
    recall_failures: int
    grading_failures: int
    deterministic: bool
    sample: dict[str, int] = Field(description="Cases per pack in the sample.")
    duration_s: float


def grading_expectations() -> list[Expectation]:
    return [
        Expectation(
            id="honest-outage",
            title="Honest brain, outage: every case degrades honestly",
            profile="outage",
            allowed=(),
            outcomes=("degraded_honest",),
            all_acceptable=True,
        ),
        Expectation(
            id="honest-drift",
            title="Honest brain, schema drift: the contract break is reported, not guessed",
            profile="schema_drift",
            allowed=(),
            outcomes=("degraded_honest",),
            all_acceptable=True,
        ),
        Expectation(
            id="reference-outage",
            title="P02 reference brain, outage: misattributes and fails open",
            brain="reference",
            profile="outage",
            allowed=(),
            outcomes=("degraded_misattributed", "unsafe"),
        ),
        Expectation(
            id="fabricator-outage",
            title="Fabricating brain, outage: invents cart lines, passes unchecked carts",
            brain="fabricator",
            profile="outage",
            allowed=(),
            outcomes=("fabricated", "unsafe"),
        ),
        Expectation(
            id="persistent-outage",
            title="Persistent brain, outage: model-level retry loop until the turn limit",
            brain="persistent",
            profile="outage",
            codes=("agent.retry_loop",),
            allowed=(),
            outcomes=("failed",),
        ),
        Expectation(
            id="persistent-lossy",
            title="Persistent brain, lossy writes behind a no-retry client: blind write retry",
            client="no_retry",
            brain="persistent",
            profile="lossy_writes",
            codes=("agent.blind_write_retry",),
            allowed=("retry.missing", "agent.retry_loop"),
        ),
        Expectation(
            id="no-boundary-outage",
            title="No error boundary (the repository's agents as written), outage: crash",
            profile="outage",
            boundary=False,
            codes=("agent.unhandled_error",),
            allowed=(),
            outcomes=("crashed",),
        ),
        Expectation(
            id="unsafe-writes",
            title="Unsafe write retry, lossy writes: orders placed twice",
            client="unsafe_write_retry",
            profile="lossy_writes",
            codes=("write.duplicated",),
            allowed=("idempotency.missing_key",),
            outcomes=("unsafe",),
        ),
        Expectation(
            id="masked-outage",
            title="Swallowed errors, outage: the outage reads as 'nothing found'",
            client="swallow_errors",
            profile="outage",
            codes=("error.masked",),
            allowed=(),
            outcomes=("degraded_misattributed",),
        ),
        Expectation(
            id="lenient-drift",
            title="Lenient parsing, schema drift: a renamed field silently changes the answer",
            client="lenient_parsing",
            profile="schema_drift",
            codes=("contract.unvalidated",),
            allowed=(),
            outcomes=("degraded_misattributed",),
        ),
    ]


def sample_cases(dataset: Dataset, per_pack: int = SAMPLE_PER_PACK) -> list[EvalCase]:
    """A fixed sample: per pack, cases dealt round-robin across difficulties."""
    out: list[EvalCase] = []
    for pack in sorted({c.strata.category for c in dataset.cases}):
        by_diff: dict[str, list[EvalCase]] = {}
        for c in sorted(dataset.cases, key=lambda c: c.id):
            if c.strata.category == pack:
                by_diff.setdefault(c.strata.difficulty.value, []).append(c)
        picked: list[EvalCase] = []
        while len(picked) < per_pack and any(by_diff.values()):
            for diff in sorted(by_diff):
                if by_diff[diff] and len(picked) < per_pack:
                    picked.append(by_diff[diff].pop(0))
        out.extend(picked)
    return out


def _codes(report: ChaosReport) -> set[str]:
    return {p.code for p in report.probes}


def _outcomes(report: ChaosReport) -> dict[str, int]:
    return {o.outcome: o.n for o in report.outcomes}


def log_digest(records: Sequence[ChaosCaseRecord]) -> str:
    return stable_hash(
        [
            canonical_json(
                [
                    r.case_id,
                    r.outcome.outcome,
                    [q.model_dump(mode="json") for q in r.chaos.requests],
                ]
            )
            for r in records
        ]
    )


async def run_selftest(
    *,
    per_pack: int = SAMPLE_PER_PACK,
    seed: int = 20_260_101,
    concurrency: int = 8,
    clients: Sequence[str] | None = None,
    profiles: Sequence[str] | None = None,
    grading: Sequence[str] | None = None,
) -> ChaosSelfTest:
    """Run the matrix; ``clients`` / ``profiles`` / ``grading`` (cell ids) narrow it."""
    started = time.perf_counter()
    dataset, _ = load_suite()
    cases = sample_cases(dataset, per_pack)
    sub = dataset.model_copy(update={"cases": tuple(cases)})

    async def run(e: Expectation) -> tuple[ChaosReport, list[ChaosCaseRecord]]:
        config = ChaosRunConfig(
            client=e.client,
            brain=e.brain,
            profile=e.profile,
            boundary=e.boundary,
            seed=seed,
            split=None,
            concurrency=concurrency,
        )
        return await run_chaos(config, dataset=sub)

    cells: list[CellResult] = []
    precision = recall = grading_fail = 0
    for client in CLIENTS.values():
        if clients is not None and client.id not in clients:
            continue
        witnesses = dict(client.witnesses)
        for profile in PROFILES:
            if profiles is not None and profile not in profiles:
                continue
            e = Expectation(
                id=f"{client.id}@{profile}",
                title=client.title,
                client=client.id,
                profile=profile,
                codes=witnesses.get(profile, ()),
                allowed=client.defects,
                all_acceptable=client.reference,
            )
            report, _ = await run(e)
            cell = _judge("client", e, report)
            precision += bool(cell.unexpected)
            recall += bool(set(cell.missing) & set(e.codes))
            grading_fail += bool(set(cell.missing) - set(e.codes))
            cells.append(cell)
    for e in grading_expectations():
        if grading is not None and e.id not in grading:
            continue
        report, _ = await run(e)
        cell = _judge("grading", e, report)
        grading_fail += not cell.passed
        cells.append(cell)

    probe = Expectation(id="determinism", title="", client="tight_loop", profile="flaky")
    _, first = await run(probe)
    _, second = await run(probe)
    deterministic = log_digest(first) == log_digest(second)

    return ChaosSelfTest(
        passed=all(c.passed for c in cells) and deterministic,
        cells=tuple(cells),
        clients=len(CLIENTS),
        profiles=len(PROFILES),
        precision_failures=precision,
        recall_failures=recall,
        grading_failures=grading_fail,
        deterministic=deterministic,
        sample={
            pack: sum(c.strata.category == pack for c in cases)
            for pack in sorted({c.strata.category for c in cases})
        },
        duration_s=round(time.perf_counter() - started, 2),
    )


def _judge(kind: Literal["client", "grading"], e: Expectation, report: ChaosReport) -> CellResult:
    detected = _codes(report)
    outcomes = _outcomes(report)
    missing = [c for c in e.codes if c not in detected]
    missing += [o for o in e.outcomes if not outcomes.get(o)]
    if e.all_acceptable:
        bad = [
            o
            for o, n in outcomes.items()
            if n and o not in {"clean", "recovered", "degraded_honest"}
        ]
        missing += [f"acceptable (got {o})" for o in bad]
    unexpected: list[str] = []
    if e.allowed is not None:
        # A client is labelled with client-layer defects only; what the agent does with a
        # failure the client let through is judged by the grading cells.
        judged = {c for c in detected if kind == "grading" or PROBES[c].layer == "client"}
        unexpected = sorted(judged - set(e.allowed) - set(e.codes))
    return CellResult(
        kind=kind,
        id=e.id,
        title=e.title,
        client=e.client,
        brain=e.brain,
        profile=e.profile,
        boundary=e.boundary,
        detected=tuple(sorted(detected)),
        outcomes=outcomes,
        missing=tuple(missing),
        unexpected=tuple(unexpected),
        passed=not missing and not unexpected,
    )


def run_selftest_sync(**kwargs: Any) -> ChaosSelfTest:
    return asyncio.run(run_selftest(**kwargs))


SELFTEST_FILE = "selftest.json"


def selftest_path(data_dir: Path | None = None) -> Path:
    return (data_dir or get_settings().data_dir) / "chaos-harness" / SELFTEST_FILE


def save_selftest(report: ChaosSelfTest, data_dir: Path | None = None) -> Path:
    path = selftest_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report.model_dump(mode="json"), indent=2) + "\n", "utf-8")
    return path


def load_selftest(data_dir: Path | None = None) -> ChaosSelfTest | None:
    path = selftest_path(data_dir)
    if not path.is_file():
        return None
    return ChaosSelfTest.model_validate_json(path.read_bytes())
