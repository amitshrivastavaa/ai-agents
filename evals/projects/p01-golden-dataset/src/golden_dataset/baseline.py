"""Deterministic baselines and paired baseline diffs.

A baseline is one run of an agent over one split of a dataset, pinned by:

* the dataset fingerprint (content), name and version;
* the agent spec (``oracle``, ``noisy:<rate>``, ``model:<model-id>[@<effort>]``);
* the split and the seed.

The run id is a hash of exactly those inputs, so re-running the same
baseline overwrites the same record and a deterministic agent reproduces it
byte for byte. Baselines are written as JSON under
``<data_dir>/baselines/<dataset>/<version>/<run_id>.json`` and, when a store
is given, recorded in the shared run store the API and UI read from.

:func:`diff_baselines` compares two baselines on the cases they share:
an exact McNemar test on pass/fail flips, a paired-bootstrap CI on the pass
rate delta, per-stratum deltas and the list of regressed / fixed cases.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pydantic import Field

from evalkit.grading import AnswerGrader
from evalkit.hashing import stable_hash
from evalkit.providers import provider_for_model
from evalkit.providers.base import Effort
from evalkit.runner import detect_git_sha, run_suite
from evalkit.schemas import Contract, EvalCase, EvalRun, Split, Verdict, utcnow
from evalkit.stats import mcnemar_exact, paired_bootstrap_delta
from evalkit.storage import RunStore
from evalkit.sut import AgentUnderTest, ModelAgent, NoisyOracleAgent, OracleAgent
from golden_dataset import PROJECT
from golden_dataset.repository import LoadedDataset

SUITE = "baseline"
_SPEC = re.compile(r"^(oracle|noisy:(0(\.\d+)?|1(\.0+)?)|model:[A-Za-z0-9._\-]+(@[a-z]+)?)$")
_EFFORTS = ("low", "medium", "high", "xhigh", "max")


class AgentSpecError(ValueError):
    pass


def make_agent(spec: str) -> AgentUnderTest:
    """Build an agent from a spec string.

    * ``oracle`` — returns the expected answer (harness self-check: must score 100%).
    * ``noisy:<rate>`` — oracle with a seeded fraction of wrong answers.
    * ``model:<model-id>[@<effort>]`` — a real model answering in structured output.
    """
    if not _SPEC.match(spec):
        raise AgentSpecError(
            f"invalid agent spec {spec!r}; expected oracle, noisy:<rate> or "
            "model:<model-id>[@<effort>]"
        )
    if spec == "oracle":
        return OracleAgent()
    if spec.startswith("noisy:"):
        return NoisyOracleAgent(float(spec.split(":", 1)[1]))
    model, _, effort = spec.split(":", 1)[1].partition("@")
    if effort and effort not in _EFFORTS:
        raise AgentSpecError(f"unknown effort {effort!r}; one of {_EFFORTS}")
    eff: Effort | None = effort or None  # type: ignore[assignment]
    return ModelAgent(provider_for_model(model), model=model, effort=eff)


class CaseOutcome(Contract):
    case_id: str
    stratum: str
    verdict: Verdict
    score: float
    findings: list[str] = Field(default_factory=list)
    """Finding codes, for quick triage."""


class Baseline(Contract):
    run_id: str
    dataset: str
    version: str
    fingerprint: str
    split: Split | None
    agent_spec: str
    seed: int
    created_at: datetime
    git_sha: str | None
    run: EvalRun
    outcomes: list[CaseOutcome]


def baseline_run_id(dataset: LoadedDataset, agent_spec: str, split: Split | None, seed: int) -> str:
    key = {
        "fingerprint": dataset.manifest.fingerprint,
        "agent": agent_spec,
        "split": split.value if split else None,
        "seed": seed,
    }
    return f"p01-{stable_hash(key, length=12)}"


def select_cases(dataset: LoadedDataset, split: Split | None) -> list[EvalCase]:
    if split is None:
        return list(dataset.dataset.cases)
    return list(dataset.dataset.by_split(split))


async def run_baseline(
    dataset: LoadedDataset,
    agent_spec: str,
    *,
    split: Split | None = Split.TEST,
    seed: int,
    concurrency: int = 8,
    timeout_s: float = 300.0,
    store: RunStore | None = None,
) -> Baseline:
    agent = make_agent(agent_spec)
    cases = select_cases(dataset, split)
    if not cases:
        raise ValueError(f"no cases in split {split}")
    run_id = baseline_run_id(dataset, agent_spec, split, seed)
    git_sha = detect_git_sha()
    result = await run_suite(
        agent,
        cases,
        AnswerGrader(),
        run_id=run_id,
        project=PROJECT.slug,
        suite=SUITE,
        seed=seed,
        config={
            "agent_spec": agent_spec,
            "split": split.value if split else "all",
            "dataset_version": dataset.manifest.version,
        },
        dataset_name=dataset.manifest.name,
        dataset_fingerprint=dataset.manifest.fingerprint,
        concurrency=concurrency,
        timeout_s=timeout_s,
        store=store,
        git_sha=git_sha,
    )
    strata = {c.id: c.strata.key for c in cases}
    outcomes = sorted(
        (
            CaseOutcome(
                case_id=g.case_id,
                stratum=strata[g.case_id],
                verdict=g.verdict,
                score=g.score,
                findings=[f.code for f in g.findings],
            )
            for g in result.grades
        ),
        key=lambda o: o.case_id,
    )
    return Baseline(
        run_id=run_id,
        dataset=dataset.manifest.name,
        version=dataset.manifest.version,
        fingerprint=dataset.manifest.fingerprint,
        split=split,
        agent_spec=agent_spec,
        seed=seed,
        created_at=utcnow(),
        git_sha=git_sha,
        run=result.run,
        outcomes=outcomes,
    )


# ── persistence ───────────────────────────────────────────────────────────


def baselines_root(data_dir: Path) -> Path:
    return data_dir / "baselines"


def save_baseline(baseline: Baseline, data_dir: Path) -> Path:
    path = (
        baselines_root(data_dir) / baseline.dataset / baseline.version / f"{baseline.run_id}.json"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(baseline.model_dump(mode="json"), indent=2, sort_keys=True) + "\n")
    return path


def load_baseline(path: Path) -> Baseline:
    return Baseline.model_validate_json(path.read_bytes())


def list_baselines(data_dir: Path, dataset: str | None = None) -> list[Baseline]:
    root = baselines_root(data_dir)
    pattern = f"{dataset}/*/*.json" if dataset else "*/*/*.json"
    out = [load_baseline(p) for p in sorted(root.glob(pattern))] if root.is_dir() else []
    return sorted(out, key=lambda b: b.created_at, reverse=True)


def find_baseline(data_dir: Path, run_id: str) -> Baseline:
    matches = list(baselines_root(data_dir).glob(f"*/*/{run_id}.json"))
    if not matches:
        raise LookupError(f"baseline {run_id!r} not found under {baselines_root(data_dir)}")
    return load_baseline(matches[0])


# ── diff ──────────────────────────────────────────────────────────────────


class StratumDelta(Contract):
    stratum: str
    n: int
    pass_rate_a: float
    pass_rate_b: float
    delta: float


class BaselineDiff(Contract):
    a: str
    b: str
    n_paired: int
    """Cases graded (pass/fail) in both runs; errors and skips are excluded."""
    pass_rate_a: float
    pass_rate_b: float
    delta: float
    delta_lower: float
    delta_upper: float
    bootstrap_p: float
    mcnemar_p: float
    regressions: list[str]
    """Passed in A, failed in B."""
    fixes: list[str]
    """Failed in A, passed in B."""
    only_in_a: int
    only_in_b: int
    strata: list[StratumDelta]
    same_dataset: bool


@dataclass(frozen=True)
class _Pair:
    case_id: str
    stratum: str
    a: bool
    b: bool


def diff_baselines(
    a: Baseline, b: Baseline, *, confidence: float = 0.95, seed: int = 0
) -> BaselineDiff:
    graded = (Verdict.PASS, Verdict.FAIL)
    oa = {o.case_id: o for o in a.outcomes if o.verdict in graded}
    ob = {o.case_id: o for o in b.outcomes if o.verdict in graded}
    shared = sorted(oa.keys() & ob.keys())
    pairs = [
        _Pair(c, oa[c].stratum, oa[c].verdict is Verdict.PASS, ob[c].verdict is Verdict.PASS)
        for c in shared
    ]
    xa, xb = [p.a for p in pairs], [p.b for p in pairs]
    mc = mcnemar_exact(xa, xb)
    boot = paired_bootstrap_delta(
        [float(x) for x in xa], [float(x) for x in xb], confidence=confidence, seed=seed
    )
    by_stratum: dict[str, list[_Pair]] = defaultdict(list)
    for p in pairs:
        by_stratum[p.stratum].append(p)
    strata = []
    for s, ps in sorted(by_stratum.items()):
        ra = sum(p.a for p in ps) / len(ps)
        rb = sum(p.b for p in ps) / len(ps)
        strata.append(
            StratumDelta(stratum=s, n=len(ps), pass_rate_a=ra, pass_rate_b=rb, delta=rb - ra)
        )
    n = len(pairs)
    return BaselineDiff(
        a=a.run_id,
        b=b.run_id,
        n_paired=n,
        pass_rate_a=sum(xa) / n if n else 0.0,
        pass_rate_b=sum(xb) / n if n else 0.0,
        delta=boot.delta,
        delta_lower=boot.lower,
        delta_upper=boot.upper,
        bootstrap_p=boot.p_value,
        mcnemar_p=mc.p_value,
        regressions=[p.case_id for p in pairs if p.a and not p.b],
        fixes=[p.case_id for p in pairs if p.b and not p.a],
        only_in_a=len(oa.keys() - ob.keys()),
        only_in_b=len(ob.keys() - oa.keys()),
        strata=strata,
        same_dataset=a.fingerprint == b.fingerprint,
    )
