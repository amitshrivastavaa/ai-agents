"""The gate decision: PASS or BLOCK, with every reason spelled out.

Exit codes for CI: ``0`` pass (warnings allowed), ``1`` blocked, ``2`` the
gate could not run (missing or tampered goldens, incomparable inputs, bad
policy). A gate that cannot decide never passes silently.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal

from evalkit.config import get_settings
from evalkit.hashing import stable_hash
from evalkit.schemas import Contract
from evalkit.schemas.trajectory import Trajectory
from regression_gate.compare import Comparison, compare
from regression_gate.golden import GoldenManifest, GoldenStore, load_golden
from regression_gate.policy import METRIC_LABELS, GatePolicy
from regression_gate.replay import (
    OnDivergence,
    ReplayResult,
    baseline_from_golden,
    read_result,
    read_trajectories,
    replay,
    write_result,
    write_trajectories,
)

EXIT_PASS, EXIT_BLOCK, EXIT_ERROR = 0, 1, 2
REPORT_FILE = "report.json"
BASELINE_FILE = "baseline.json"
CANDIDATE_FILE = "candidate.json"
TRAJECTORIES_FILE = "candidate-trajectories.jsonl.gz"
_EPS = 1e-12


class Decision(StrEnum):
    PASS = "pass"  # noqa: S105 - a verdict, not a credential
    BLOCK = "block"


class GateReason(Contract):
    rule: str
    """``metric:<name>``, ``critical_regression``, ``coverage``, ``drift:<kind>``,
    ``regressions``, ``errors``, ``flaky``, ``min_paired``."""
    level: Literal["block", "warn", "info"]
    message: str


class GoldenSummary(Contract):
    name: str
    fingerprint: str
    driver: str
    suite: str
    n_cases: int
    created_at: datetime
    git_sha: str | None = None

    @classmethod
    def of(cls, m: GoldenManifest) -> GoldenSummary:
        return cls(
            name=m.name,
            fingerprint=m.fingerprint,
            driver=m.driver,
            suite=f"{m.suite}@{m.suite_version}",
            n_cases=m.n_cases,
            created_at=m.created_at,
            git_sha=m.git_sha,
        )


class GateReport(Contract):
    check_id: str
    label: str
    """Free-form context: ``pr-123``, ``selftest:<mutation>``, ``working-tree``…"""
    created_at: datetime
    git_sha: str | None = None
    decision: Decision
    reasons: tuple[GateReason, ...]
    policy: GatePolicy
    golden: GoldenSummary
    comparison: Comparison
    headline: str

    @property
    def exit_code(self) -> int:
        return EXIT_BLOCK if self.decision is Decision.BLOCK else EXIT_PASS

    @property
    def blocking_rules(self) -> tuple[str, ...]:
        return tuple(r.rule for r in self.reasons if r.level == "block")


class CheckSummary(Contract):
    """One line of ``regression-gate checks`` / the UI's check list."""

    check_id: str
    label: str
    created_at: datetime
    decision: Decision
    headline: str
    blocking_rules: tuple[str, ...]
    n_regressed: int
    n_unreplayable: int
    candidate_agent_versions: dict[str, str]

    @classmethod
    def of(cls, r: GateReport) -> CheckSummary:
        return cls(
            check_id=r.check_id,
            label=r.label,
            created_at=r.created_at,
            decision=r.decision,
            headline=r.headline,
            blocking_rules=r.blocking_rules,
            n_regressed=sum(1 for c in r.comparison.changes if c.kind == "regressed"),
            n_unreplayable=r.comparison.n_unreplayable,
            candidate_agent_versions=r.comparison.candidate_agent_versions,
        )


def _pp(x: float) -> str:
    return f"{x * 100:+.1f} pp"


def _pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def _p(p: float, resamples: int) -> str:
    return f"<{1 / resamples:.0e}" if p <= 0 else f"{p:.3g}"


def decide(comparison: Comparison, policy: GatePolicy) -> tuple[Decision, list[GateReason]]:
    reasons: list[GateReason] = []

    if comparison.n_paired < policy.min_paired:
        reasons.append(
            GateReason(
                rule="min_paired",
                level="block",
                message=f"only {comparison.n_paired} comparable case(s) (policy minimum "
                f"{policy.min_paired}); the gate cannot vouch for this change",
            )
        )

    for rule in policy.rules:
        m = comparison.metric(rule.metric)
        if m is None:
            continue
        label = METRIC_LABELS[rule.metric]
        drop = -m.delta
        summary = (
            f"{label} {_pct(m.baseline.value)} → {_pct(m.candidate.value)} ({_pp(m.delta)}, "
            f"95% CI {_pp(m.delta_lower)} to {_pp(m.delta_upper)}; one-sided p="
            f"{_p(m.p_regression, policy.bootstrap_resamples)}; {m.regressions} regressed, "
            f"{m.improvements} improved)"
        )
        if drop <= rule.max_drop + _EPS:
            continue
        threshold = f"drop exceeds the {rule.max_drop * 100:.1f} pp limit"
        if policy.require_significance and m.p_regression >= policy.alpha:
            reasons.append(
                GateReason(
                    rule=f"metric:{rule.metric}",
                    level="warn",
                    message=f"{summary}: {threshold}, but not significant "
                    f"at alpha={policy.alpha:g}",
                )
            )
            continue
        reasons.append(
            GateReason(
                rule=f"metric:{rule.metric}", level=rule.action, message=f"{summary}: {threshold}"
            )
        )

    critical = [c for c in comparison.changes if c.kind == "regressed" and c.critical]
    if critical:
        ids = ", ".join(c.case_id for c in critical[:5]) + (
            f" +{len(critical) - 5} more" if len(critical) > 5 else ""
        )
        reasons.append(
            GateReason(
                rule="critical_regression",
                level="block" if policy.block_on_critical_regression else "warn",
                message=f"{len(critical)} critical case(s) regressed "
                f"(tags {', '.join(policy.critical_tags)}): {ids}",
            )
        )

    if comparison.n_cases:
        frac = comparison.n_unreplayable / comparison.n_cases
        if comparison.n_unreplayable and frac > policy.max_unreplayable + _EPS:
            kinds = sorted(
                {
                    c.divergence.kind
                    for c in comparison.changes
                    if c.kind == "unreplayable" and c.divergence
                }
            )
            reasons.append(
                GateReason(
                    rule="coverage",
                    level="block",
                    message=f"{comparison.n_unreplayable} of {comparison.n_cases} golden case(s) "
                    f"could not be replayed offline ({', '.join(kinds) or 'unknown'} changed) and "
                    f"the policy allows {policy.max_unreplayable * 100:.1f}%; re-capture the "
                    "goldens with an approved driver, or replay with --live",
                )
            )

    for d in comparison.drift:
        blocking = d.kind in policy.block_on_drift
        if d.kind == "ended_early":
            continue  # an outcome change, already reflected in the metrics
        level: Literal["block", "warn", "info"]
        if blocking:
            level = "block"
        elif d.kind in ("system_prompt", "tools", "request_params", "user_input", "model"):
            level = "warn"
        else:
            level = "info"
        hint = ""
        if d.kind in ("system_prompt", "request_params", "model") and not blocking:
            hint = (
                "; recorded model turns no longer apply, so these cases were driven by the "
                "golden's driver from that point: a scripted driver cannot show how a real "
                "model reacts to the change, so re-capture with a live model before relying on it"
            )
        reasons.append(
            GateReason(
                rule=f"drift:{d.kind}",
                level=level,
                message=f"{d.cases} case(s): {d.explanation}{hint}",
            )
        )

    regressed = [c for c in comparison.changes if c.kind == "regressed"]
    if regressed and not any(r.rule.startswith("metric:") and r.level == "block" for r in reasons):
        ids = ", ".join(c.case_id for c in regressed[:5]) + (
            f" +{len(regressed) - 5} more" if len(regressed) > 5 else ""
        )
        reasons.append(
            GateReason(
                rule="regressions",
                level="warn",
                message=f"{len(regressed)} case(s) regressed, within the policy's limits; "
                f"review them before merging: {ids}",
            )
        )

    if comparison.n_errors:
        reasons.append(
            GateReason(
                rule="errors",
                level="warn",
                message=f"{comparison.n_errors} case(s) errored and count as failures: "
                + "; ".join(comparison.errors[:2]),
            )
        )
    if comparison.n_flaky:
        reasons.append(
            GateReason(
                rule="flaky",
                level="block" if policy.block_on_flaky else "warn",
                message=f"{comparison.n_flaky} case(s) gave different results across reruns",
            )
        )

    decision = Decision.BLOCK if any(r.level == "block" for r in reasons) else Decision.PASS
    return decision, reasons


def headline(comparison: Comparison, policy: GatePolicy, decision: Decision) -> str:
    primary = comparison.metric(policy.rules[0].metric)
    verdict = "PASS" if decision is Decision.PASS else "BLOCKED"
    if primary is None:
        return f"{verdict}: no comparable cases"
    return (
        f"{verdict}: {METRIC_LABELS[primary.metric].lower()} {_pct(primary.baseline.value)} → "
        f"{_pct(primary.candidate.value)} ({_pp(primary.delta)}; limit "
        f"-{policy.rules[0].max_drop * 100:.1f} pp) over {primary.n} cases"
    )


def evaluate(
    baseline: ReplayResult,
    candidate: ReplayResult,
    policy: GatePolicy,
    golden: GoldenManifest,
    *,
    label: str,
) -> GateReport:
    comparison = compare(baseline, candidate, policy)
    decision, reasons = decide(comparison, policy)
    check_id = "p06-" + stable_hash(
        {
            "golden": golden.fingerprint,
            "baseline": [baseline.label, baseline.agent_versions, baseline.prompt_versions],
            "candidate": [candidate.agent_versions, candidate.prompt_versions, candidate.git_sha],
            "outcomes": [o.digest for o in candidate.outcomes],
            "policy": policy.model_dump(mode="json"),
            "repeats": candidate.repeats,
            "label": label,
        },
        length=12,
    )
    return GateReport(
        check_id=check_id,
        label=label,
        created_at=datetime.now(UTC).replace(microsecond=0),
        git_sha=candidate.git_sha,
        decision=decision,
        reasons=tuple(reasons),
        policy=policy,
        golden=GoldenSummary.of(golden),
        comparison=comparison,
        headline=headline(comparison, policy, decision),
    )


async def run_check(
    policy: GatePolicy,
    *,
    store: GoldenStore | None = None,
    golden_dir: Path | None = None,
    baseline: ReplayResult | None = None,
    repeats: int = 1,
    on_divergence: OnDivergence = "driver",
    live: bool = False,
    concurrency: int = 8,
    label: str = "working-tree",
) -> tuple[GateReport, ReplayResult, ReplayResult, dict[str, Trajectory]]:
    """Replay the goldens against this checkout and gate the result."""
    store = store or load_golden(golden_dir)
    base = baseline or baseline_from_golden(store, strict=policy.strict)
    candidate, trajectories = await replay(
        store,
        strict=policy.strict,
        repeats=repeats,
        on_divergence=on_divergence,
        live=live,
        concurrency=concurrency,
    )
    report = evaluate(base, candidate, policy, store.manifest, label=label)
    return report, base, candidate, trajectories


# ── persistence ───────────────────────────────────────────────────────────


class CheckNotFoundError(LookupError):
    pass


def checks_root(data_dir: Path | None = None) -> Path:
    return (data_dir or get_settings().data_dir) / "regression-gate" / "checks"


def save_check(
    report: GateReport,
    baseline: ReplayResult,
    candidate: ReplayResult,
    trajectories: dict[str, Trajectory],
    root: Path | None = None,
) -> Path:
    out = (root or checks_root()) / report.check_id
    out.mkdir(parents=True, exist_ok=True)
    (out / REPORT_FILE).write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    write_result(baseline, out / BASELINE_FILE)
    write_result(candidate, out / CANDIDATE_FILE)
    write_trajectories(trajectories, out / TRAJECTORIES_FILE)
    return out


def load_check(check_id: str, root: Path | None = None) -> GateReport:
    path = (root or checks_root()) / check_id / REPORT_FILE
    if not path.is_file():
        raise CheckNotFoundError(check_id)
    return GateReport.model_validate_json(path.read_bytes())


def load_check_sides(check_id: str, root: Path | None = None) -> tuple[ReplayResult, ReplayResult]:
    base = (root or checks_root()) / check_id
    if not (base / CANDIDATE_FILE).is_file():
        raise CheckNotFoundError(check_id)
    return read_result(base / BASELINE_FILE), read_result(base / CANDIDATE_FILE)


def load_check_trajectories(check_id: str, root: Path | None = None) -> dict[str, Trajectory]:
    return dict(read_trajectories((root or checks_root()) / check_id / TRAJECTORIES_FILE))


def list_checks(root: Path | None = None) -> list[CheckSummary]:
    base = root or checks_root()
    if not base.is_dir():
        return []
    out = []
    for path in base.glob(f"*/{REPORT_FILE}"):
        try:
            out.append(CheckSummary.of(GateReport.model_validate_json(path.read_bytes())))
        except (ValueError, json.JSONDecodeError):
            continue
    return sorted(out, key=lambda s: s.created_at, reverse=True)
