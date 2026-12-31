"""Audit a built dataset: the gate a dataset must pass before anyone trusts it.

Each check is independent and reports a pass/fail with detail, so an audit
of a hand-edited or ingested dataset shows *everything* that is wrong at
once rather than stopping at the first problem.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from pydantic import Field

from evalkit.grading import grade_answer
from evalkit.hashing import stable_hash
from evalkit.schemas import Contract, Dataset, Split, Verdict
from evalkit.sut import corrupt_answer
from golden_dataset.builder import case_id_for
from golden_dataset.manifest import DatasetManifest
from golden_dataset.pii import scan


class AuditCheck(Contract):
    name: str
    passed: bool
    detail: str
    failures: list[str] = Field(default_factory=list)
    """Offending case ids (truncated to 50)."""


class AuditReport(Contract):
    dataset: str
    version: str
    passed: bool
    checks: list[AuditCheck]


@dataclass
class _Ctx:
    dataset: Dataset
    manifest: DatasetManifest
    checks: list[AuditCheck] = field(default_factory=list)

    def add(self, name: str, failures: list[str], ok_detail: str, fail_detail: str) -> None:
        self.checks.append(
            AuditCheck(
                name=name,
                passed=not failures,
                detail=ok_detail if not failures else f"{fail_detail} ({len(failures)})",
                failures=sorted(failures)[:50],
            )
        )


def _ids(ctx: _Ctx) -> None:
    bad = [
        c.id
        for c in ctx.dataset.cases
        if c.id
        != case_id_for(c.strata.category, c.strata.difficulty, c.input, c.context, c.expected)
    ]
    ctx.add(
        "content_addressed_ids",
        bad,
        "every id matches its content digest",
        "ids that do not match their content (edited after build?)",
    )


def _pii(ctx: _Ctx) -> None:
    bad = [c.id for c in ctx.dataset.cases if scan(c.model_dump(mode="json"))]
    ctx.add("residual_pii", bad, "no detectable PII", "cases with detectable PII")


def _strata(ctx: _Ctx) -> None:
    cfg = ctx.manifest.config
    counts = Counter(c.strata.key for c in ctx.dataset.cases)
    expected = set(cfg.strata_keys)
    bad = [
        f"{k}={counts.get(k, 0)}"
        for k in sorted(expected)
        if counts.get(k, 0) < cfg.min_per_stratum
    ]
    bad += [f"unexpected stratum {k}" for k in sorted(set(counts) - expected)]
    ctx.add(
        "strata_balance",
        bad,
        f"{len(expected)} strata, each ≥ {cfg.min_per_stratum} (min {min(counts.values())})",
        "strata below minimum",
    )


def _splits(ctx: _Ctx) -> None:
    cfg = ctx.manifest.config
    n_holdout = sum(1 for c in ctx.dataset.cases if c.split is Split.HOLDOUT)
    bad = [] if n_holdout >= cfg.min_holdout else [f"holdout={n_holdout}"]
    ctx.add(
        "holdout_size", bad, f"holdout has {n_holdout} ≥ {cfg.min_holdout}", "holdout too small"
    )
    # Leakage: identical (input, expected) in two splits.
    seen: dict[str, set[Split]] = defaultdict(set)
    ids: dict[str, list[str]] = defaultdict(list)
    for c in ctx.dataset.cases:
        k = stable_hash({"input": c.input, "expected": c.expected})
        seen[k].add(c.split)
        ids[k].append(c.id)
    leaks = [i for k, s in seen.items() if len(s) > 1 for i in ids[k]]
    ctx.add(
        "split_leakage", leaks, "no content shared across splits", "cases duplicated across splits"
    )


def _canary(ctx: _Ctx) -> None:
    canary = ctx.manifest.contamination.canary
    bad = [c.id for c in ctx.dataset.cases if c.context.get("_canary") != canary]
    ctx.add("canary", bad, "canary present in every case", "cases missing the canary")


def _provenance(ctx: _Ctx) -> None:
    bad = [
        c.id
        for c in ctx.dataset.cases
        if not (c.provenance.pii_scrubbed and c.provenance.contamination_checked)
    ]
    ctx.add(
        "provenance",
        bad,
        "every case is scrubbed and contamination-checked",
        "cases not marked scrubbed/checked",
    )


def _oracle(ctx: _Ctx) -> None:
    """Graders must accept the oracle (and its alternates) and reject a wrong answer.

    A case the grader cannot fail is not measuring anything; one it cannot
    pass is a broken oracle.
    """
    not_pass, not_fail = [], []
    for c in ctx.dataset.cases:
        for ans in [c.expected.answer, *c.expected.acceptable]:
            if grade_answer(c, ans).verdict is not Verdict.PASS:
                not_pass.append(c.id)
                break
        if grade_answer(c, corrupt_answer(c)).verdict is not Verdict.FAIL:
            not_fail.append(c.id)
    ctx.add(
        "oracle_passes",
        not_pass,
        "grader accepts every oracle answer",
        "oracle answers the grader rejects",
    )
    ctx.add(
        "oracle_discriminates",
        not_fail,
        "grader rejects a corrupted answer on every case",
        "cases the grader cannot fail",
    )


def _manifest_counts(ctx: _Ctx) -> None:
    m = ctx.manifest.counts
    actual = Counter(c.strata.key for c in ctx.dataset.cases)
    bad = (
        []
        if dict(actual) == m.by_stratum and m.total == len(ctx.dataset.cases)
        else ["manifest counts differ from cases"]
    )
    ctx.add("manifest_counts", bad, "manifest counts match the cases", "manifest drift")


CHECKS = (_ids, _pii, _strata, _splits, _canary, _provenance, _oracle, _manifest_counts)


def audit(dataset: Dataset, manifest: DatasetManifest) -> AuditReport:
    ctx = _Ctx(dataset=dataset, manifest=manifest)
    for check in CHECKS:
        check(ctx)
    return AuditReport(
        dataset=dataset.name,
        version=dataset.version,
        passed=all(c.passed for c in ctx.checks),
        checks=ctx.checks,
    )
