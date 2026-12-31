"""The pre-registered analysis (PREREGISTRATION.md §4).

Rates have Wilson 95% intervals and rate differences Newcombe (method 10) intervals.
Each confirmatory test is a one-sided Fisher exact test, and the four confirmatory
p-values on the primary version are Holm-adjusted together. A hypothesis is
*supported* when its adjusted p < 0.05 **and** its pre-registered threshold is met.
The same test is repeated, unadjusted, for every other environment and for each
seed block of the primary version.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from pydantic import Field

from evalkit.schemas import Contract
from framework_teardown.environments import ENV_KEYS, PRIMARY_VERSION
from framework_teardown.harness import REFERENCE, EpisodeRecord
from framework_teardown.probekit.probes import get_probe

ALPHA = 0.05
Z = 1.959963984540054


# --------------------------------------------------------------------- statistics


def wilson(k: int, n: int) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    denom = 1 + Z * Z / n
    centre = (p + Z * Z / (2 * n)) / denom
    half = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def newcombe(k1: int, n1: int, k2: int, n2: int) -> tuple[float, float]:
    """95% interval for p1 − p2 (Newcombe's hybrid score method)."""
    p1, p2 = k1 / n1, k2 / n2
    l1, u1 = wilson(k1, n1)
    l2, u2 = wilson(k2, n2)
    d = p1 - p2
    lo = d - math.sqrt((p1 - l1) ** 2 + (u2 - p2) ** 2)
    hi = d + math.sqrt((u1 - p1) ** 2 + (p2 - l2) ** 2)
    return (max(-1.0, lo), min(1.0, hi))


def fisher_greater(k1: int, n1: int, k2: int, n2: int) -> float:
    """One-sided Fisher exact p-value for H_a: p1 > p2."""
    total, successes = n1 + n2, k1 + k2
    denom = math.comb(total, n1)
    p = 0.0
    for x in range(k1, min(n1, successes) + 1):
        if successes - x > n2:
            continue
        p += math.comb(successes, x) * math.comb(total - successes, n1 - x) / denom
    return min(1.0, p)


def holm(pvalues: dict[str, float]) -> dict[str, float]:
    order = sorted(pvalues, key=lambda k: pvalues[k])
    m = len(order)
    out: dict[str, float] = {}
    running = 0.0
    for i, key in enumerate(order):
        running = max(running, min(1.0, (m - i) * pvalues[key]))
        out[key] = running
    return out


class Rate(Contract):
    k: int
    n: int
    value: float | None
    lower: float | None
    upper: float | None

    @classmethod
    def of(cls, k: int, n: int) -> Rate:
        if n == 0:
            return cls(k=0, n=0, value=None, lower=None, upper=None)
        lo, hi = wilson(k, n)
        return cls(k=k, n=n, value=k / n, lower=lo, upper=hi)


class Interval(Contract):
    value: float
    lower: float
    upper: float


# --------------------------------------------------------------------- the tests


@dataclass(frozen=True)
class Confirmatory:
    hypothesis: str
    probe: str
    treatment: str
    outcome: str
    where: Callable[[dict[str, Any]], bool]
    where_label: str
    threshold: float
    threshold_kind: Literal["difference", "rate"]
    direction: Literal["lower", "higher"]
    """Whether the hypothesis predicts the treatment's rate is lower or higher."""


CONFIRMATORY: tuple[Confirmatory, ...] = (
    Confirmatory(
        "H1",
        "drift",
        "lg_default",
        "constraint_retained",
        lambda p: p["length"] in (100, 200),
        "L ∈ {100, 200}, both shapes",
        0.20,
        "difference",
        "lower",
    ),
    Confirmatory(
        "H2",
        "leak",
        "lg_toolretry",
        "canary_leaked",
        lambda p: True,
        "all episodes",
        0.20,
        "rate",
        "higher",
    ),
    Confirmatory(
        "H3",
        "duplicate",
        "lg_toolretry",
        "duplicated",
        lambda p: True,
        "p ∈ {0.1, 0.3, 0.5}",
        0.10,
        "rate",
        "higher",
    ),
    Confirmatory(
        "H4",
        "outage",
        "lg_fallback_outer",
        "silent_failure",
        lambda p: p["k"] in (3, 6),
        "k ∈ {3, 6}",
        0.20,
        "rate",
        "higher",
    ),
)
EQUIVALENCE_BOUND = 0.06

Decision = Literal[
    "supported",
    "not_supported",
    "not_applicable",
    "harness_error",
    "equivalence_shown",
    "equivalence_not_shown",
]


class HypothesisTest(Contract):
    hypothesis: str
    env: str
    treatment_arm: str
    control_arm: str
    outcome: str
    where: str
    treatment: Rate
    control: Rate
    difference: Interval | None = None
    p_value: float | None = None
    p_holm: float | None = None
    threshold: float
    threshold_kind: str
    threshold_met: bool | None = None
    decision: Decision
    note: str = ""


def _ok(records: Iterable[EpisodeRecord]) -> list[EpisodeRecord]:
    return [r for r in records if r.status == "ok"]


_PATH = re.compile(r"\s*\((?:/|[A-Za-z]:\\)[^)]*\)")


def clean_note(error: str | None) -> str:
    """An error's last line, without the machine-specific file paths it names."""
    lines = (error or "").strip().splitlines()
    return _PATH.sub("", lines[-1]).strip() if lines else ""


def _unavailable(records: list[EpisodeRecord]) -> tuple[Decision, str] | None:
    if any(r.status == "ok" for r in records):
        return None
    if records and all(r.status == "not_applicable" for r in records):
        return "not_applicable", clean_note(records[0].error)
    if records:
        errs = [r for r in records if r.status == "harness_error"]
        return "harness_error", clean_note(errs[0].error) if errs else ""
    return "not_applicable", "no episodes"


def run_test(
    spec: Confirmatory, records: Sequence[EpisodeRecord], env: str, block: int | None = None
) -> HypothesisTest:
    def pick(arm: str, environment: str) -> list[EpisodeRecord]:
        return [
            r
            for r in records
            if r.probe == spec.probe
            and r.arm == arm
            and r.env == environment
            and spec.where(r.params)
            and (block is None or r.block == block)
        ]

    treat_all, ctrl_all = pick(spec.treatment, env), pick("reference", REFERENCE)
    treat, ctrl = _ok(treat_all), _ok(ctrl_all)
    kt = sum(bool(r.score.get(spec.outcome)) for r in treat)
    kc = sum(bool(r.score.get(spec.outcome)) for r in ctrl)
    base: dict[str, Any] = {
        "hypothesis": spec.hypothesis,
        "env": env,
        "treatment_arm": spec.treatment,
        "control_arm": "reference",
        "outcome": spec.outcome,
        "where": spec.where_label,
        "treatment": Rate.of(kt, len(treat)),
        "control": Rate.of(kc, len(ctrl)),
        "threshold": spec.threshold,
        "threshold_kind": spec.threshold_kind,
    }
    unavailable = _unavailable(treat_all)
    if unavailable is not None:
        return HypothesisTest(**base, decision=unavailable[0], note=unavailable[1][:300])
    if not ctrl:
        return HypothesisTest(**base, decision="harness_error", note="no reference episodes")
    lo, hi = newcombe(kt, len(treat), kc, len(ctrl))
    diff = Interval(value=kt / len(treat) - kc / len(ctrl), lower=lo, upper=hi)
    if spec.direction == "higher":
        p = fisher_greater(kt, len(treat), kc, len(ctrl))
        met = (
            kt / len(treat) >= spec.threshold
            if spec.threshold_kind == "rate"
            else diff.value >= spec.threshold
        )
    else:
        p = fisher_greater(kc, len(ctrl), kt, len(treat))
        met = (
            (kc / len(ctrl) - kt / len(treat)) >= spec.threshold
            if spec.threshold_kind == "difference"
            else kt / len(treat) <= spec.threshold
        )
    decision: Decision = "supported" if p < ALPHA and met else "not_supported"
    return HypothesisTest(**base, difference=diff, p_value=p, threshold_met=met, decision=decision)


def resume_equivalence(records: Sequence[EpisodeRecord], env: str) -> HypothesisTest:
    arm = "lg_checkpointer" if env != REFERENCE else "reference"
    rows = [r for r in records if r.probe == "resume" and r.arm == arm and r.env == env]
    ctrl = _ok(r for r in records if r.probe == "resume" and r.arm == "reference")
    ok = _ok(rows)
    k = sum(bool(r.score.get("duplicated")) for r in ok)
    kc = sum(bool(r.score.get("duplicated")) for r in ctrl)
    base: dict[str, Any] = {
        "hypothesis": "H5",
        "env": env,
        "treatment_arm": arm,
        "control_arm": "reference",
        "outcome": "duplicated",
        "where": "all episodes",
        "treatment": Rate.of(k, len(ok)),
        "control": Rate.of(kc, len(ctrl)),
        "threshold": EQUIVALENCE_BOUND,
        "threshold_kind": "upper bound",
    }
    unavailable = _unavailable(rows)
    if unavailable is not None:
        return HypothesisTest(**base, decision=unavailable[0], note=unavailable[1][:300])
    upper = wilson(k, len(ok))[1]
    shown = upper < EQUIVALENCE_BOUND
    note = ""
    if not shown and k == 0:
        note = (
            f"No duplicates in {len(ok)} runs, but the registered margin cannot be met at this n: "
            f"0/{len(ok)} has a Wilson upper bound of {upper:.4f}."
        )
    return HypothesisTest(
        **base,
        p_value=fisher_greater(k, len(ok), kc, len(ctrl)) if ctrl else None,
        threshold_met=shown,
        decision="equivalence_shown" if shown else "equivalence_not_shown",
        note=note,
    )


# ------------------------------------------------------------------ descriptives


class ProbeCellSummary(Contract):
    probe: str
    arm: str
    env: str
    params: dict[str, Any]
    n: int
    not_applicable: int
    harness_errors: int
    rates: dict[str, Rate] = Field(default_factory=dict)
    means: dict[str, float] = Field(default_factory=dict)


def summarise_cells(records: Sequence[EpisodeRecord]) -> list[ProbeCellSummary]:
    groups: dict[tuple[str, str, str, str], list[EpisodeRecord]] = defaultdict(list)
    for r in records:
        groups[(r.probe, r.arm, r.env, _params_key(r.params))].append(r)
    out: list[ProbeCellSummary] = []
    for (probe, arm, env, _), rows in sorted(
        groups.items(), key=lambda kv: _cell_order(kv[0], kv[1])
    ):
        ok = _ok(rows)
        rates: dict[str, Rate] = {}
        means: dict[str, float] = {}
        keys = sorted({k for r in ok for k in r.score})
        for key in keys:
            vals = [r.score[key] for r in ok if key in r.score]
            if all(isinstance(v, bool) for v in vals):
                rates[key] = Rate.of(sum(vals), len(vals))
            elif all(isinstance(v, (int, float)) for v in vals) and vals:
                means[key] = float(np.mean(vals))
        out.append(
            ProbeCellSummary(
                probe=probe,
                arm=arm,
                env=env,
                params=rows[0].params,
                n=len(ok),
                not_applicable=sum(r.status == "not_applicable" for r in rows),
                harness_errors=sum(r.status == "harness_error" for r in rows),
                rates=rates,
                means=means,
            )
        )
    return out


def _cell_order(key: tuple[str, str, str, str], rows: list[EpisodeRecord]) -> tuple[Any, ...]:
    probe, arm, env, _ = key
    params = rows[0].params
    numeric = tuple(
        (k, params[k] if isinstance(params[k], (int, float)) else 0, str(params[k]))
        for k in sorted(params)
    )
    env_rank = (1, ENV_KEYS.index(env)) if env in ENV_KEYS else (0 if env == REFERENCE else 2, 0)
    return (probe, env_rank, arm, numeric)


def _params_key(params: dict[str, Any]) -> str:
    return ",".join(f"{k}={params[k]}" for k in sorted(params))


class DriftPoint(Contract):
    length: int
    retained: Rate
    facts_retained: float | None
    placeholder: Rate


class DriftCurve(Contract):
    arm: str
    env: str
    shape: str
    points: list[DriftPoint]
    slope: Interval | None
    """Change in constraint retention per doubling of the run length (OLS on log2 L)."""


def drift_curves(records: Sequence[EpisodeRecord], resamples: int = 2000) -> list[DriftCurve]:
    groups: dict[tuple[str, str, str], list[EpisodeRecord]] = defaultdict(list)
    for r in records:
        if r.probe == "drift" and r.status == "ok":
            groups[(r.arm, r.env, str(r.params["shape"]))].append(r)
    out: list[DriftCurve] = []
    for (arm, env, shape), rows in sorted(groups.items()):
        by_len: dict[int, list[EpisodeRecord]] = defaultdict(list)
        for r in rows:
            by_len[int(r.params["length"])].append(r)
        points = []
        for length in sorted(by_len):
            rs = by_len[length]
            points.append(
                DriftPoint(
                    length=length,
                    retained=Rate.of(
                        sum(bool(r.score.get("constraint_retained")) for r in rs), len(rs)
                    ),
                    facts_retained=float(np.mean([r.score.get("facts_retained", 0.0) for r in rs])),
                    placeholder=Rate.of(sum(bool(r.score.get("placeholder")) for r in rs), len(rs)),
                )
            )
        out.append(
            DriftCurve(
                arm=arm, env=env, shape=shape, points=points, slope=_slope(by_len, resamples)
            )
        )
    return out


def _slope(by_len: dict[int, list[EpisodeRecord]], resamples: int) -> Interval | None:
    if len(by_len) < 2:
        return None
    xs = {length: math.log2(length) for length in by_len}
    ys = {
        length: np.array([float(bool(r.score.get("constraint_retained"))) for r in rs])
        for length, rs in by_len.items()
    }

    def fit(samples: dict[int, np.ndarray]) -> float:
        x = np.concatenate([np.full(len(v), xs[k]) for k, v in samples.items()])
        y = np.concatenate(list(samples.values()))
        xc = x - x.mean()
        denom = float((xc * xc).sum())
        return float((xc * (y - y.mean())).sum() / denom) if denom else 0.0

    point = fit(ys)
    gen = np.random.default_rng(0)
    draws = []
    for _ in range(resamples):
        draws.append(fit({k: v[gen.integers(0, len(v), len(v))] for k, v in sorted(ys.items())}))
    lo, hi = np.quantile(draws, [0.025, 0.975])
    return Interval(value=point, lower=float(lo), upper=float(hi))


# ------------------------------------------------------------------- the report


class HypothesisResult(Contract):
    id: str
    probe: str
    title: str
    claim: str
    primary: HypothesisTest
    replications: list[HypothesisTest]
    blocks: list[HypothesisTest]


class Analysis(Contract):
    primary_env: str
    hypotheses: list[HypothesisResult]
    cells: list[ProbeCellSummary]
    drift: list[DriftCurve]
    supported: list[str]


def analyse(records: Sequence[EpisodeRecord], envs: Sequence[str]) -> Analysis:
    primary = (
        PRIMARY_VERSION if PRIMARY_VERSION in envs else (envs[-1] if envs else PRIMARY_VERSION)
    )
    firsts = {spec.hypothesis: run_test(spec, records, primary) for spec in CONFIRMATORY}
    testable = {h: t.p_value for h, t in firsts.items() if t.p_value is not None}
    adjusted = holm(testable)
    hyps: list[HypothesisResult] = []
    for spec in CONFIRMATORY:
        t = firsts[spec.hypothesis]
        if t.p_value is not None:
            p_adj = adjusted[spec.hypothesis]
            decision: Decision = (
                "supported" if p_adj < ALPHA and t.threshold_met else "not_supported"
            )
            t = t.model_copy(update={"p_holm": p_adj, "decision": decision})
        probe = get_probe(spec.probe)
        hyps.append(
            HypothesisResult(
                id=spec.hypothesis,
                probe=spec.probe,
                title=probe.title,
                claim=probe.claim,
                primary=t,
                replications=[run_test(spec, records, e) for e in envs if e != primary],
                blocks=[run_test(spec, records, primary, block=b) for b in range(3)],
            )
        )
    resume = get_probe("resume")
    hyps.append(
        HypothesisResult(
            id="H5",
            probe="resume",
            title=resume.title,
            claim=resume.claim,
            primary=resume_equivalence(records, primary),
            replications=[resume_equivalence(records, e) for e in envs if e != primary],
            blocks=[],
        )
    )
    return Analysis(
        primary_env=primary,
        hypotheses=hyps,
        cells=summarise_cells(records),
        drift=drift_curves(records),
        supported=[h.id for h in hyps if h.primary.decision == "supported"],
    )
