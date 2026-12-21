"""A panel run: judge the reference set, debias, calibrate, aggregate, report.

1. Build (or load) the reference set.
2. Every judge scores every reply on every criterion, and judges every pair
   **twice**, once in each order.
3. Per judge, on the calibration split: the verbosity slope, the score map and
   the confidence map (:func:`judge_panel.aggregate.fit_judge`).
4. Per reply × criterion: the panel score, its spread, and routing to the
   review queue.
5. On the test split: every judge and every panel variant against the experts
   (the ablation), position, verbosity and self-preference reports, confidence
   calibration, and the acceptance check: the calibrated panel's κ against
   individual experts must reach the experts' κ with each other.

A run with only simulated judges is deterministic: the same spec gives the
same id and the same numbers. A run with any live judge needs a budget and
every live judge's key; it is refused before any call otherwise.
"""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import Field, model_validator

from evalkit.config import get_settings
from evalkit.hashing import stable_hash
from evalkit.logging import get_logger
from evalkit.schemas._base import Contract
from evalkit.schemas.run import Estimate
from evalkit.stats.intervals import wilson_interval
from judge_panel.aggregate import (
    CellKey,
    JudgeModel,
    KappaComparison,
    PanelCell,
    QueueStats,
    ReviewEntry,
    build_cells,
    compare_with_experts,
    exact_agreement,
    experts_alpha,
    fit_judge,
    judges_alpha,
    kappa_vs_consensus,
    queue_stats,
    review_queue,
)
from judge_panel.calibration import ReliabilityBin, ece, reliability, round_score
from judge_panel.debias import (
    ExcludePolicy,
    PositionReport,
    Preference,
    SelfPreferenceReport,
    VerbosityReport,
    excluded_from_pair,
    item_residuals,
    peer_baseline,
    position_report,
    probe_preferences,
    residuals,
    self_preference_report,
    slope_estimate,
    swap_verdict,
)
from judge_panel.judges import Budget, LiveJudge, LiveUnavailable, check_live
from judge_panel.reference import ReferenceSet, ReferenceSpec, build, from_labelset, log_words
from judge_panel.rubric import DEFAULT_RUBRIC, PanelRubric
from judge_panel.schemas import JudgeFailure, JudgeSpec, JudgeUsage, PairLabel, PointLabel
from judge_panel.simulate import OFFLINE_PANEL, make_simulated

log = get_logger(__name__)


ORDERS: tuple[Literal["AB", "BA"], ...] = ("AB", "BA")


class RunError(ValueError):
    pass


class PanelRunSpec(Contract):
    name: str | None = None
    reference: ReferenceSpec = Field(default_factory=ReferenceSpec)
    labelset: str | None = None
    """Use a stored Project 08 label set (ingested real labels) instead of a synthetic set."""
    judges: list[JudgeSpec] = Field(default_factory=lambda: list(OFFLINE_PANEL))
    budget_usd: float | None = Field(default=None, gt=0)
    concurrency: int = Field(default=8, ge=1, le=64)
    spread_threshold: float = Field(default=1.0, gt=0, le=2)
    length_normalise: bool = True
    per_criterion_calibration: bool = True
    length_guard: float = Field(default=0.2, ge=0)
    """In pairwise judging, a judge with a measured length bias abstains on pairs whose
    lengths differ by at least this much in ln(words) (0.2 ≈ 22% longer)."""
    exclude_self: ExcludePolicy = "flagged"
    pairwise: bool = True
    seed: int = 7

    @model_validator(mode="after")
    def _check(self) -> PanelRunSpec:
        ids = [j.id for j in self.judges]
        if len(set(ids)) != len(ids):
            raise ValueError("judge ids must be unique")
        if not 1 <= len(ids) <= 7:
            raise ValueError("a panel has 1 to 7 judges")
        return self

    @property
    def live(self) -> bool:
        return any(not j.simulated for j in self.judges)


class ConfidenceReport(Contract):
    method: str
    ece_before: float | None
    ece_after: float | None
    bins_before: list[ReliabilityBin]
    bins_after: list[ReliabilityBin]


class JudgeReport(Contract):
    judge: JudgeSpec
    simulated: bool
    leniency: float
    kappa: KappaComparison | None
    """Raw scores against individual experts, test split."""
    kappa_vs_consensus: float | None
    exact_agreement: float | None
    position: PositionReport | None
    verbosity: VerbosityReport
    self_preference: SelfPreferenceReport
    confidence: ConfidenceReport
    model: JudgeModel


class AblationRow(Contract):
    id: str
    label: str
    kappa: KappaComparison | None
    kappa_vs_consensus: float | None
    exact_agreement: float | None


class PairwiseSummary(Contract):
    quality_pairs: int
    verbosity_probes: int
    agreement_single_order: float | None
    """Panel majority of single-order answers, no exclusion, vs the experts (quality pairs)."""
    agreement_debiased: float | None
    """Panel majority after swap checks, self-preference exclusion and the length guard."""
    reversals_single_order: float | None
    """Among pairs the experts decided, the share the panel decided the other way."""
    reversals_debiased: float | None
    padded_preferred_single_order: Estimate | None
    padded_preferred_debiased: Estimate | None
    disagreements: int
    """Pairs where included judges picked opposite replies (routed to review)."""


class Acceptance(Contract):
    swap_checked_every_pair: bool
    disagreements_routed: bool
    panel_kappa_reaches_experts: bool
    comparison: KappaComparison | None
    """The calibrated panel on every test cell."""
    auto_decided: KappaComparison | None
    """The calibrated panel on the test cells it decides alone (not routed to review)."""


class PanelRunSummary(Contract):
    id: str
    name: str
    created_at: str
    mode: Literal["simulated", "live", "mixed"]
    judges: list[str]
    reference: str
    items: int
    panel_kappa: float | None
    experts_kappa: float | None
    passed: bool
    cost_usd: float


class PanelRun(Contract):
    id: str
    name: str
    created_at: str
    duration_s: float
    spec: PanelRunSpec
    mode: Literal["simulated", "live", "mixed"]
    rubric_version: str
    reference_id: str
    reference_name: str
    reference_counts: dict[str, int]
    criteria: list[str]
    experts_alpha: Estimate | None
    judges_alpha: Estimate | None
    judges_alpha_by_criterion: dict[str, Estimate | None]
    judges: list[JudgeReport]
    ablation: list[AblationRow]
    per_criterion: dict[str, KappaComparison | None]
    pairwise: PairwiseSummary | None
    queue: QueueStats
    acceptance: Acceptance
    usage: list[JudgeUsage]
    failures: list[JudgeFailure]
    budget_usd: float | None
    spent_usd: float
    notes: list[str] = Field(default_factory=list)

    def summary(self) -> PanelRunSummary:
        c = self.acceptance.comparison
        return PanelRunSummary(
            id=self.id,
            name=self.name,
            created_at=self.created_at,
            mode=self.mode,
            judges=[j.judge.id for j in self.judges],
            reference=self.reference_name,
            items=self.reference_counts.get("items", 0),
            panel_kappa=c.panel_vs_experts.value if c else None,
            experts_kappa=c.experts_vs_experts.value if c else None,
            passed=self.acceptance.panel_kappa_reaches_experts,
            cost_usd=round(self.spent_usd, 6),
        )


class PanelLabels(Contract):
    """The bulky part of a run, stored next to it: every label, cell and queue entry."""

    run_id: str
    point: list[PointLabel]
    pair: list[PairLabel]
    cells: list[PanelCell]
    pair_verdicts: dict[str, dict[str, Any]]
    queue: list[ReviewEntry]


# ------------------------------------------------------------------- judging


class _Usage:
    def __init__(self, judge: str, simulated: bool) -> None:
        self.judge, self.simulated = judge, simulated
        self.calls = self.failed = self.inp = self.out = 0
        self.cost = 0.0
        self.latencies: list[float] = []

    def freeze(self) -> JudgeUsage:
        return JudgeUsage(
            judge=self.judge,
            calls=self.calls,
            failed=self.failed,
            input_tokens=self.inp,
            output_tokens=self.out,
            cost_usd=round(self.cost, 6),
            latency_ms_p50=float(np.median(self.latencies)) if self.latencies else 0.0,
            simulated=self.simulated,
        )


async def _judge_all(
    spec: PanelRunSpec,
    ref: ReferenceSet,
    rubric: PanelRubric,
    budget: Budget,
    providers: dict[str, Any] | None,
    progress: Callable[[int, int], None] | None,
) -> tuple[list[PointLabel], list[PairLabel], list[JudgeFailure], dict[str, _Usage]]:
    point: list[PointLabel] = []
    pair: list[PairLabel] = []
    failures: list[JudgeFailure] = []
    usage = {j.id: _Usage(j.id, j.simulated) for j in spec.judges}
    pairs = ref.pairs if spec.pairwise else []
    total = len(spec.judges) * (len(ref.items) + 2 * len(pairs))
    done = 0

    def tick() -> None:
        nonlocal done
        done += 1
        if progress is not None and (done % 50 == 0 or done == total):
            progress(done, total)

    for j in spec.judges:
        if j.simulated:
            sim = make_simulated(j, spec.seed)
            for r in ref.items:
                point.extend(sim.grade(r, rubric))
                usage[j.id].calls += 1
                tick()
            for p in pairs:
                for order in ORDERS:
                    first, second = (p.a, p.b) if order == "AB" else (p.b, p.a)
                    w, conf, why = sim.compare(p.id, ref.by_id[first], ref.by_id[second])
                    pair.append(
                        PairLabel(
                            judge=j.id,
                            pair_id=p.id,
                            order=order,
                            winner=w,
                            confidence=conf,
                            rationale=why,
                        )
                    )
                    usage[j.id].calls += 1
                    tick()

    live = [
        LiveJudge(j, budget, (providers or {}).get(j.id)) for j in spec.judges if not j.simulated
    ]
    if not live:
        return point, pair, failures, usage
    sem = asyncio.Semaphore(spec.concurrency)
    lock = asyncio.Lock()

    async def record(judge: LiveJudge, target: str, res: Any) -> None:
        u = usage[judge.spec.id]
        u.calls += 1
        u.cost += res.cost_usd
        u.inp += res.input_tokens
        u.out += res.output_tokens
        u.latencies.append(res.latency_ms)
        if res.error is not None:
            u.failed += 1
            failures.append(
                JudgeFailure(
                    judge=judge.spec.id, target=target, kind=res.error[0], detail=res.error[1]
                )
            )
        tick()

    async def grade(judge: LiveJudge, r: Any) -> None:
        async with sem:
            labels, res = await judge.grade(r, rubric)
        async with lock:
            point.extend(labels)
            await record(judge, f"item:{r.id}", res)

    async def compare(judge: LiveJudge, p: Any, order: Literal["AB", "BA"]) -> None:
        first, second = (p.a, p.b) if order == "AB" else (p.b, p.a)
        async with sem:
            verdict, res = await judge.compare(ref.by_id[first], ref.by_id[second], rubric)
        async with lock:
            if verdict is not None:
                pair.append(
                    PairLabel(
                        judge=judge.spec.id,
                        pair_id=p.id,
                        order=order,
                        winner=verdict[0],
                        confidence=verdict[1],
                        rationale=verdict[2],
                    )
                )
            await record(judge, f"pair:{p.id}:{order}", res)

    tasks = [grade(lj, r) for lj in live for r in ref.items]
    tasks += [compare(lj, p, o) for lj in live for p in pairs for o in ORDERS]
    await asyncio.gather(*tasks)
    for lj in live:
        await lj.provider.aclose()
    return point, pair, failures, usage


# ------------------------------------------------------------------- analysis


def _comparison_for(
    ref: ReferenceSet, pred: dict[CellKey, int], test: set[str], seed: int
) -> tuple[KappaComparison | None, float | None, float | None]:
    k = compare_with_experts(ref, pred, test, seed=seed)
    kc = kappa_vs_consensus(ref, pred, test)
    ea = exact_agreement(ref, pred, test)
    return k, (None if np.isnan(kc) else kc), (None if np.isnan(ea) else ea)


def _pair_majority(votes: Sequence[Preference]) -> Preference:
    """Signed vote: each A is +1, each B −1, a tie abstains; the sign decides."""
    total = sum(1 if v == "A" else -1 if v == "B" else 0 for v in votes)
    return "A" if total > 0 else "B" if total < 0 else "tie"


def analyse(
    spec: PanelRunSpec,
    ref: ReferenceSet,
    point: list[PointLabel],
    pair: list[PairLabel],
) -> dict[str, Any]:
    seed = spec.seed
    test = {r.id for r in ref.split_items("test")}
    by_judge: dict[str, list[PointLabel]] = defaultdict(list)
    for lab in point:
        by_judge[lab.judge].append(lab)
    models: dict[str, JudgeModel] = {}
    raw_slopes: dict[str, Estimate | None] = {}
    for j in spec.judges:
        models[j.id], raw_slopes[j.id] = fit_judge(
            j,
            by_judge[j.id],
            ref,
            length_normalise=spec.length_normalise,
            per_criterion=spec.per_criterion_calibration,
            seed=seed,
        )
    # Self-preference, measured relative to the peers: on the calibration split to
    # decide exclusion, on the test split to report.
    family = {j.id: j.family for j in spec.judges}
    cal = {r.id for r in ref.split_items("calibration")}
    res_by = {j.id: item_residuals(by_judge[j.id], ref) for j in spec.judges}
    baselines = {
        j.id: peer_baseline(j.id, res_by, family, ref) if len(spec.judges) > 1 else None
        for j in spec.judges
    }
    excluding: set[str] = set()
    for j in spec.judges:
        flag = self_preference_report(
            j.id, j.family, by_judge[j.id], ref, seed=seed, baseline=baselines[j.id], items=cal
        ).flagged
        if spec.exclude_self == "always" or (spec.exclude_self == "flagged" and flag):
            excluding.add(j.id)
        models[j.id] = models[j.id].model_copy(
            update={"self_preferring": flag, "excluded_on_own_family": j.id in excluding}
        )
    cells = build_cells(
        ref,
        spec.judges,
        dict(by_judge),
        models,
        excluding=excluding,
        spread_threshold=spec.spread_threshold,
    )

    # Pairwise: verdicts per judge, then the panel.
    pair_by: dict[str, dict[tuple[str, str], PairLabel]] = defaultdict(dict)
    for pl in pair:
        pair_by[pl.judge][(pl.pair_id, pl.order)] = pl
    pair_verdicts: dict[str, dict[str, Any]] = {}
    quality = [p for p in ref.pairs if p.kind == "quality"]
    probes = [p for p in ref.pairs if p.kind == "verbosity"]
    disagreements = 0
    single_panel: dict[str, Preference] = {}
    debiased_panel: dict[str, Preference] = {}
    for p in ref.pairs:
        per: dict[str, Any] = {}
        single_votes: list[Preference] = []
        votes: list[Preference] = []
        for j in spec.judges:
            ab, ba = pair_by[j.id].get((p.id, "AB")), pair_by[j.id].get((p.id, "BA"))
            v, consistent = swap_verdict(ab, ba)
            ra, rb = ref.by_id[p.a], ref.by_id[p.b]
            abstain: str | None = None
            if excluded_from_pair(family[j.id], ra, rb, j.id in excluding):
                abstain = "own_family"
            elif (
                models[j.id].verbosity_slope != 0.0
                and abs(log_words(ra) - log_words(rb)) >= spec.length_guard
            ):
                abstain = "length"
            per[j.id] = {
                "ab": ab.preferred if ab else None,
                "ba": ba.preferred if ba else None,
                "verdict": v,
                "consistent": consistent,
                "abstained": abstain,
            }
            if ab is not None:
                single_votes.append(ab.preferred)
            if v is not None and abstain is None:
                votes.append(v)
        panel = _pair_majority(votes)
        split = "A" in votes and "B" in votes
        disagreements += split
        single_panel[p.id] = _pair_majority(single_votes)
        debiased_panel[p.id] = panel
        pair_verdicts[p.id] = {
            "kind": p.kind,
            "split": p.split,
            "judges": per,
            "panel": panel,
            "human": ref.human_preference(p),
            "disagreement": split,
        }

    test_quality = [p for p in quality if p.split == "test"]

    def agree(verdicts: dict[str, Preference]) -> float | None:
        q = test_quality
        return sum(verdicts[p.id] == ref.human_preference(p) for p in q) / len(q) if q else None

    def reversals(verdicts: dict[str, Preference]) -> float | None:
        """Share of decisive expert preferences the panel got the wrong way round."""
        q = [p for p in test_quality if ref.human_preference(p) != "tie"]
        flips = {"A": "B", "B": "A"}
        return (
            sum(verdicts[p.id] == flips[ref.human_preference(p)] for p in q) / len(q) if q else None
        )

    def padded_rate(verdicts: dict[str, Preference]) -> Estimate | None:
        tp = [p for p in probes if p.split == "test"]
        n, padded, _ = probe_preferences(tp, verdicts, ref)
        return wilson_interval(padded, n) if n else None

    pairwise = (
        PairwiseSummary(
            quality_pairs=len(quality),
            verbosity_probes=len(probes),
            agreement_single_order=agree(single_panel),
            agreement_debiased=agree(debiased_panel),
            reversals_single_order=reversals(single_panel),
            reversals_debiased=reversals(debiased_panel),
            padded_preferred_single_order=padded_rate(single_panel),
            padded_preferred_debiased=padded_rate(debiased_panel),
            disagreements=disagreements,
        )
        if ref.pairs and spec.pairwise
        else None
    )

    # Per judge reports.
    reports: list[JudgeReport] = []
    for j in spec.judges:
        labs = by_judge[j.id]
        pred = {(lab.item_id, lab.criterion): lab.score for lab in labs}
        k, kc, ea = _comparison_for(ref, pred, test, seed)
        m = models[j.id]
        # Verbosity.
        verdicts: dict[str, Preference] = {}
        for p in probes:
            v, _ = swap_verdict(pair_by[j.id].get((p.id, "AB")), pair_by[j.id].get((p.id, "BA")))
            if v is not None:
                verdicts[p.id] = v
        n_probe, padded, concise = probe_preferences(probes, verdicts, ref)
        adj = {(lab.item_id, lab.criterion): m.adjusted(lab, ref) for lab in labs}
        g, x, y = residuals(labs, ref, test, adj)
        verbosity = VerbosityReport(
            judge=j.id,
            probes=n_probe,
            prefers_padded=wilson_interval(padded, n_probe) if n_probe else None,
            prefers_concise=concise / n_probe if n_probe else None,
            slope=raw_slopes[j.id],
            corrected=m.verbosity_slope != 0.0,
            correction_slope=m.verbosity_slope,
            slope_after=slope_estimate(g, x, y, seed=seed),
            mean_log_words=m.mean_log_words,
        )
        # Confidence.
        conf: list[float] = []
        correct: list[bool] = []
        for lab in labs:
            if lab.item_id in test:
                c = ref.consensus(lab.item_id, lab.criterion)
                if c is not None:
                    conf.append(lab.confidence)
                    correct.append(lab.score == c)
        after = m.confidence_map.apply(conf)
        confidence = ConfidenceReport(
            method=m.confidence_map.method,
            ece_before=ece(conf, correct) if conf else None,
            ece_after=ece(after, correct) if conf else None,
            bins_before=reliability(conf, correct),
            bins_after=reliability(after, correct),
        )
        reports.append(
            JudgeReport(
                judge=j,
                simulated=j.simulated,
                leniency=m.leniency,
                kappa=k,
                kappa_vs_consensus=kc,
                exact_agreement=ea,
                position=position_report(j.id, ref.pairs, pair_by[j.id], ref)
                if spec.pairwise and ref.pairs
                else None,
                verbosity=verbosity,
                self_preference=self_preference_report(
                    j.id, j.family, labs, ref, seed=seed, baseline=baselines[j.id], items=test
                ),
                confidence=confidence,
                model=m,
            )
        )

    # Panel variants (ablation).
    raw_by_cell: dict[CellKey, list[int]] = defaultdict(list)
    adj_by_cell: dict[CellKey, list[float]] = defaultdict(list)
    for j in spec.judges:
        for lab in by_judge[j.id]:
            key = (lab.item_id, lab.criterion)
            raw_by_cell[key].append(lab.score)
            if not (j.id in excluding and ref.by_id[lab.item_id].author == j.family):
                adj_by_cell[key].append(models[j.id].adjusted(lab, ref))
    variants: list[tuple[str, str, dict[CellKey, int]]] = [
        (
            "panel_raw",
            "Panel, raw (median vote)",
            {k: int(np.median(v)) for k, v in raw_by_cell.items() if v},
        ),
        (
            "panel_debiased",
            "Panel, length-normalised, self-preference excluded",
            {k: round_score(float(np.mean(v))) for k, v in adj_by_cell.items() if v},
        ),
        (
            "panel_calibrated",
            "Panel, debiased and calibrated",
            {(c.item_id, c.criterion): c.panel_score for c in cells if c.panel_score is not None},
        ),
    ]
    ablation: list[AblationRow] = []
    for r in reports:
        ablation.append(
            AblationRow(
                id=f"judge:{r.judge.id}",
                label=f"{r.judge.label}, raw",
                kappa=r.kappa,
                kappa_vs_consensus=r.kappa_vs_consensus,
                exact_agreement=r.exact_agreement,
            )
        )
    for vid, label, pred in variants:
        k, kc, ea = _comparison_for(ref, pred, test, seed)
        ablation.append(
            AblationRow(id=vid, label=label, kappa=k, kappa_vs_consensus=kc, exact_agreement=ea)
        )
    final = variants[-1][2]
    comparison = compare_with_experts(ref, final, test, seed=seed)
    per_criterion = {
        cid: compare_with_experts(
            ref, {k: v for k, v in final.items() if k[1] == cid}, test, seed=seed
        )
        for cid in ref.criteria
    }
    stats = queue_stats(cells, spec.spread_threshold)
    queue = review_queue(cells)
    queued_items = {e.item_id for e in queue}
    routed = all(c.item_id in queued_items for c in cells if c.flags)
    swap_all = (
        all(
            (p.id, "AB") in pair_by[j.id] and (p.id, "BA") in pair_by[j.id]
            for j in spec.judges
            for p in ref.pairs
        )
        if spec.pairwise
        else False
    )
    acceptance = Acceptance(
        swap_checked_every_pair=swap_all and spec.pairwise,
        disagreements_routed=routed,
        panel_kappa_reaches_experts=comparison is not None and comparison.difference.value >= 0,
        comparison=comparison,
        auto_decided=compare_with_experts(
            ref,
            {
                (c.item_id, c.criterion): c.panel_score
                for c in cells
                if c.panel_score is not None and not c.flags
            },
            test,
            seed=seed,
        ),
    )
    judge_ids = [j.id for j in spec.judges]
    return {
        "cells": cells,
        "queue": queue,
        "pair_verdicts": pair_verdicts,
        "reports": reports,
        "ablation": ablation,
        "per_criterion": per_criterion,
        "pairwise": pairwise,
        "queue_stats": stats,
        "acceptance": acceptance,
        "experts_alpha": experts_alpha(ref, test, seed=seed),
        "judges_alpha": judges_alpha(cells, judge_ids, seed=seed),
        "judges_alpha_by_criterion": {
            cid: judges_alpha(cells, judge_ids, cid, seed=seed) for cid in ref.criteria
        },
    }


# ------------------------------------------------------------------ the run


def load_reference(spec: PanelRunSpec, data_dir: Path | None = None) -> ReferenceSet:
    if spec.labelset:
        from disagreement_miner.labels import load as load_labelset

        ls = load_labelset(spec.labelset, data_dir)
        if ls is None:
            raise RunError(f"no stored label set {spec.labelset!r}")
        return from_labelset(ls, spec.reference.calibration_share, spec.seed)
    return build(spec.reference)


def preflight(spec: PanelRunSpec, ref: ReferenceSet) -> None:
    """Refuse a run that cannot complete, before any model call."""
    if spec.live and spec.budget_usd is None:
        raise RunError("a run with live judges needs budget_usd (a hard spend cap)")
    for j in spec.judges:
        if j.simulated:
            if ref.source != "synthetic":
                raise RunError(
                    f"{j.id}: simulated judges need the synthetic reference set; "
                    "use live judges for ingested labels"
                )
            make_simulated(j, spec.seed)
        else:
            try:
                check_live(j)
            except LiveUnavailable as exc:
                raise RunError(str(exc)) from exc


async def run_panel(
    spec: PanelRunSpec,
    *,
    rubric: PanelRubric = DEFAULT_RUBRIC,
    providers: dict[str, Any] | None = None,
    progress: Callable[[int, int], None] | None = None,
    data_dir: Path | None = None,
    skip_preflight: bool = False,
) -> tuple[PanelRun, PanelLabels]:
    """Run the panel. ``providers`` maps judge id → provider (tests inject fakes)."""
    started = datetime.now(UTC)
    ref = load_reference(spec, data_dir)
    if not skip_preflight:
        preflight(spec, ref)
    elif spec.live and spec.budget_usd is None:
        raise RunError("a run with live judges needs budget_usd (a hard spend cap)")
    budget = Budget(spec.budget_usd)
    point, pair, failures, usage = await _judge_all(spec, ref, rubric, budget, providers, progress)
    if not point:
        raise RunError("no judge produced a label; see the failures")
    a = analyse(spec, ref, point, pair)
    sims = {j.simulated for j in spec.judges}
    mode: Literal["simulated", "live", "mixed"] = (
        "simulated" if sims == {True} else "live" if sims == {False} else "mixed"
    )
    created = started.isoformat()
    ident = stable_hash(
        [spec.model_dump(mode="json"), rubric.version, ref.id]
        + ([] if mode == "simulated" else [created]),
        length=12,
    )
    run_id = f"jp-{ident}"
    notes: list[str] = []
    if mode != "live":
        notes.append(
            "Simulated judges are a stated behavioural model with planted biases; their "
            "numbers describe no real model."
        )
    if ref.source == "synthetic":
        notes.append(
            "Expert labels come from Project 08's simulated annotator panel, not real people."
        )
    authors = {r.author for r in ref.items if r.author is not None}
    if not authors & {j.family for j in spec.judges}:
        notes.append(
            "No judge shares a family with any reply's author, so self-preference cannot be "
            "measured on this reference set (replies need an author family that matches a judge)."
        )
    if budget.refused:
        notes.append(f"{budget.refused} live calls were not sent: they could have crossed the cap.")
    counts = {
        "items": len(ref.items),
        "calibration_items": len(ref.split_items("calibration")),
        "test_items": len(ref.split_items("test")),
        "pairs": len(ref.pairs),
        "quality_pairs": sum(p.kind == "quality" for p in ref.pairs),
        "verbosity_probes": sum(p.kind == "verbosity" for p in ref.pairs),
        "human_labels": len(ref.human_labels),
        "annotators": len(ref.annotators),
    }
    run = PanelRun(
        id=run_id,
        name=spec.name or f"{mode} panel of {len(spec.judges)} on {counts['items']} replies",
        created_at=created,
        duration_s=round((datetime.now(UTC) - started).total_seconds(), 3),
        spec=spec,
        mode=mode,
        rubric_version=rubric.version,
        reference_id=ref.id,
        reference_name=ref.name,
        reference_counts=counts,
        criteria=ref.criteria,
        experts_alpha=a["experts_alpha"],
        judges_alpha=a["judges_alpha"],
        judges_alpha_by_criterion=a["judges_alpha_by_criterion"],
        judges=a["reports"],
        ablation=a["ablation"],
        per_criterion=a["per_criterion"],
        pairwise=a["pairwise"],
        queue=a["queue_stats"],
        acceptance=a["acceptance"],
        usage=[usage[j.id].freeze() for j in spec.judges],
        failures=failures,
        budget_usd=spec.budget_usd,
        spent_usd=round(budget.spent, 6),
        notes=notes,
    )
    labels = PanelLabels(
        run_id=run_id,
        point=point,
        pair=pair,
        cells=a["cells"],
        pair_verdicts=a["pair_verdicts"],
        queue=a["queue"],
    )
    log.info(
        "panel_run_complete",
        run_id=run_id,
        mode=mode,
        items=counts["items"],
        passed=run.acceptance.panel_kappa_reaches_experts,
    )
    return run, labels


# ---------------------------------------------------------------- persistence


def runs_dir(data_dir: Path | None = None) -> Path:
    return (data_dir or get_settings().data_dir) / "judge-panel" / "runs"


def save(run: PanelRun, labels: PanelLabels, data_dir: Path | None = None) -> Path:
    d = runs_dir(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{run.id}.json"
    (d / f"{run.id}.labels.json").write_text(labels.model_dump_json(), "utf-8")
    path.write_text(run.model_dump_json(indent=1), "utf-8")
    return path


def _safe(run_id: str) -> str:
    if not run_id.startswith("jp-") or not run_id[3:].isalnum():
        raise RunError(f"invalid run id {run_id!r}")
    return run_id


def load(run_id: str, data_dir: Path | None = None) -> PanelRun | None:
    path = runs_dir(data_dir) / f"{_safe(run_id)}.json"
    return PanelRun.model_validate_json(path.read_text("utf-8")) if path.is_file() else None


def load_labels(run_id: str, data_dir: Path | None = None) -> PanelLabels | None:
    path = runs_dir(data_dir) / f"{_safe(run_id)}.labels.json"
    return PanelLabels.model_validate_json(path.read_text("utf-8")) if path.is_file() else None


def list_runs(data_dir: Path | None = None) -> list[PanelRunSummary]:
    d = runs_dir(data_dir)
    if not d.is_dir():
        return []
    out = []
    for p in d.glob("jp-*.json"):
        if p.name.endswith(".labels.json"):
            continue
        try:
            out.append(PanelRun.model_validate_json(p.read_text("utf-8")).summary())
        except ValueError:
            continue
    return sorted(out, key=lambda s: s.created_at, reverse=True)


def export_jsonl(run: PanelRun, labels: PanelLabels, include_panel: bool = True) -> str:
    """Judge labels as JSON lines, in the format Project 08 ingests (its judge-label rows
    accept exactly these keys, so stated confidence is not exported)."""
    lines = [
        json.dumps(
            {
                "item_id": lab.item_id,
                "criterion": lab.criterion,
                "score": lab.score,
                "rationale": lab.rationale,
                "judge": lab.judge,
                "rubric_version": run.rubric_version,
            }
        )
        for lab in labels.point
    ]
    if include_panel:
        lines += [
            json.dumps(
                {
                    "item_id": c.item_id,
                    "criterion": c.criterion,
                    "score": c.panel_score,
                    "rationale": f"panel of {len(c.included)}: "
                    + ", ".join(f"{j}={c.raw[j]}" for j in c.included),
                    "judge": "panel",
                    "rubric_version": run.rubric_version,
                }
            )
            for c in labels.cells
            if c.panel_score is not None
        ]
    return "\n".join(lines) + "\n"
