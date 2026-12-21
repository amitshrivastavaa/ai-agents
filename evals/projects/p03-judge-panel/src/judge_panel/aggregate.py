"""From individual judges to one panel verdict, and how it compares with the experts.

**Per judge** (fitted on the calibration split, :class:`JudgeModel`):

1. length normalisation, when the judge shows a verbosity slope
   (:mod:`judge_panel.debias`);
2. an isotonic map from the normalised score to the expected expert score,
   which removes leniency or strictness;
3. a confidence map (isotonic or Platt) from stated confidence to the
   probability that the experts agree.

**Panel** (per reply × criterion, a :class:`PanelCell`): the mean of the calibrated
scores of the judges that may decide on that reply (never the reply's own
author family), rounded to the scale. The **spread** is the range of those
calibrated scores. A cell whose spread reaches the threshold, or that fewer
than two judges could score, goes to the **human review queue**.

**Agreement with the experts** is measured the only fair way: the panel
against *individual* experts, compared with experts against each other, both
as quadratic-weighted κ over the same cells. (Against a majority of experts a
judge can look better than any person, because the majority averages out each
person's noise.) The difference has a bootstrap interval that resamples
replies.

Krippendorff's α across the judges' raw scores (ordinal) is the panel's own
consistency, next to the experts' α on the same replies.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Literal

import numpy as np
from pydantic import Field

from disagreement_miner.agreement import alpha_estimate
from evalkit.schemas._base import Contract
from evalkit.schemas.run import Estimate
from judge_panel.calibration import ConfidenceMap, Isotonic, round_score
from judge_panel.debias import excluded, residuals, slope_estimate
from judge_panel.reference import ReferenceSet, log_words
from judge_panel.schemas import JudgeSpec, PointLabel

K = 3
_W = np.array([[(i - j) ** 2 for j in range(K)] for i in range(K)], dtype=float) / (K - 1) ** 2

CellKey = tuple[str, str]
MIN_MAP_POINTS = 20
MIN_CRITERION_POINTS = 60


def kappa_counts(cm: np.ndarray) -> np.ndarray:
    """Quadratic-weighted κ from a K×K count matrix (or a stack of them)."""
    cm = np.asarray(cm, dtype=float)
    n = cm.sum(axis=(-2, -1), keepdims=True)
    p = cm / np.where(n == 0, 1, n)
    rows, cols = p.sum(axis=-1), p.sum(axis=-2)
    expected = rows[..., :, None] * cols[..., None, :]
    obs = (p * _W).sum(axis=(-2, -1))
    exp = (expected * _W).sum(axis=(-2, -1))
    with np.errstate(invalid="ignore", divide="ignore"):
        out = 1.0 - obs / exp
    return np.asarray(out)


# ------------------------------------------------------------------ per judge


class JudgeModel(Contract):
    judge: str
    family: str
    mean_log_words: float
    verbosity_slope: float = 0.0
    """Applied length correction (0 when no slope was found)."""
    score_map: Isotonic | None = None
    """Pooled map from adjusted score to the expected expert score."""
    criterion_maps: dict[str, Isotonic] = Field(default_factory=dict)
    """Per-criterion maps, where the calibration split has enough labels for one."""
    confidence_map: ConfidenceMap = Field(default_factory=lambda: ConfidenceMap(method="none"))
    leniency: float = 0.0
    """Mean (judge − mean expert) on the calibration split, before any correction."""
    self_preferring: bool = False
    """Flagged for self-preference on the calibration split (relative to its peers)."""
    excluded_on_own_family: bool = False
    """Whether the run's exclusion policy makes it sit out on its own family's replies."""

    def adjusted(self, label: PointLabel, ref: ReferenceSet) -> float:
        lw = log_words(ref.by_id[label.item_id])
        return label.score - self.verbosity_slope * (lw - self.mean_log_words)

    def calibrated(self, label: PointLabel, ref: ReferenceSet) -> float:
        v = self.adjusted(label, ref)
        m = self.criterion_maps.get(label.criterion, self.score_map)
        return float(m.predict(v)) if m is not None else v


def fit_judge(
    spec: JudgeSpec,
    labels: Sequence[PointLabel],
    ref: ReferenceSet,
    *,
    length_normalise: bool = True,
    per_criterion: bool = True,
    seed: int = 0,
) -> tuple[JudgeModel, Estimate | None]:
    """Fit one judge's corrections on the calibration split; also return its raw slope."""
    cal = {r.id for r in ref.split_items("calibration")}
    mine = [lab for lab in labels if lab.item_id in cal]
    lws = [log_words(ref.by_id[lab.item_id]) for lab in mine]
    mean_lw = float(np.mean(lws)) if lws else 0.0
    g, x, y = residuals(mine, ref, cal)
    slope = slope_estimate(g, x, y, seed=seed)
    applied = slope.value if (length_normalise and slope is not None and slope.lower > 0) else 0.0
    if length_normalise and slope is not None and slope.upper < 0:
        applied = slope.value
    model = JudgeModel(
        judge=spec.id,
        family=spec.family,
        mean_log_words=mean_lw,
        verbosity_slope=applied,
        leniency=float(np.mean(y)) if y else 0.0,
    )
    xs: list[float] = []
    ys: list[float] = []
    by_crit: dict[str, tuple[list[float], list[float]]] = defaultdict(lambda: ([], []))
    conf: list[float] = []
    correct: list[bool] = []
    for lab in mine:
        hm = ref.human_mean(lab.item_id, lab.criterion)
        if hm is None:
            continue
        xs.append(model.adjusted(lab, ref))
        ys.append(hm)
        by_crit[lab.criterion][0].append(xs[-1])
        by_crit[lab.criterion][1].append(hm)
        cons = ref.consensus(lab.item_id, lab.criterion)
        if cons is not None:
            conf.append(lab.confidence)
            correct.append(lab.score == cons)
    score_map = Isotonic.fit(xs, ys) if len(xs) >= MIN_MAP_POINTS else None
    criterion_maps = {
        cid: Isotonic.fit(cx, cy)
        for cid, (cx, cy) in by_crit.items()
        if per_criterion and len(cx) >= MIN_CRITERION_POINTS
    }
    return (
        model.model_copy(
            update={
                "score_map": score_map,
                "criterion_maps": criterion_maps,
                "confidence_map": ConfidenceMap.fit(conf, correct),
            }
        ),
        slope,
    )


# ------------------------------------------------------------------------ cells


class PanelCell(Contract):
    item_id: str
    criterion: str
    split: Literal["calibration", "test"]
    raw: dict[str, int]
    calibrated: dict[str, float]
    included: list[str]
    panel: float | None
    panel_score: int | None
    spread: float | None
    consensus: int | None
    human_mean: float | None
    flags: list[str] = Field(default_factory=list)


def build_cells(
    ref: ReferenceSet,
    specs: Sequence[JudgeSpec],
    labels: dict[str, list[PointLabel]],
    models: dict[str, JudgeModel],
    *,
    excluding: frozenset[str] | set[str] = frozenset(),
    spread_threshold: float = 1.0,
) -> list[PanelCell]:
    """``excluding``: judges that sit out on replies of their own family."""
    by: dict[CellKey, dict[str, PointLabel]] = defaultdict(dict)
    for jid, labs in labels.items():
        for lab in labs:
            by[(lab.item_id, lab.criterion)][jid] = lab
    family = {s.id: s.family for s in specs}
    cells: list[PanelCell] = []
    for r in ref.items:
        for cid in ref.criteria:
            got = by.get((r.id, cid), {})
            raw = {j: lab.score for j, lab in got.items()}
            cal = {j: models[j].calibrated(lab, ref) for j, lab in got.items() if j in models}
            included = [j for j in cal if not excluded(family[j], r, j in excluding)]
            flags: list[str] = []
            vals = [cal[j] for j in included]
            panel = float(np.mean(vals)) if vals else None
            spread = float(max(vals) - min(vals)) if len(vals) >= 2 else None
            if len(vals) < 2:
                flags.append("fewer_than_two_judges")
            if spread is not None and spread >= spread_threshold:
                flags.append("judges_disagree")
            cells.append(
                PanelCell(
                    item_id=r.id,
                    criterion=cid,
                    split=r.split,
                    raw=raw,
                    calibrated={j: round(v, 4) for j, v in cal.items()},
                    included=sorted(included),
                    panel=panel,
                    panel_score=round_score(panel) if panel is not None else None,
                    spread=spread,
                    consensus=ref.consensus(r.id, cid),
                    human_mean=ref.human_mean(r.id, cid),
                    flags=flags,
                )
            )
    return cells


# ---------------------------------------------------------- agreement with experts


def _item_counts(
    ref: ReferenceSet, pred: dict[CellKey, int], items: Iterable[str]
) -> tuple[list[str], np.ndarray, np.ndarray]:
    """Per item: 3×3 counts of (prediction, expert) and of (expert, other expert), over the
    cells that have a prediction."""
    ids = sorted(items)  # a set's order varies by process; the bootstrap must not
    ph = np.zeros((len(ids), K, K))
    hh = np.zeros((len(ids), K, K))
    for i, item_id in enumerate(ids):
        for cid in ref.criteria:
            labs = ref.labels_by_cell.get((item_id, cid), [])
            p = pred.get((item_id, cid))
            if p is None:
                continue  # experts are compared on the same cells as the prediction
            for h in labs:
                ph[i, p, h.score] += 1
            for a in labs:
                for b in labs:
                    if a.annotator_id != b.annotator_id:
                        hh[i, a.score, b.score] += 1
    return ids, ph, hh


class KappaComparison(Contract):
    panel_vs_experts: Estimate
    experts_vs_experts: Estimate
    difference: Estimate
    """Panel minus experts; ≥ 0 means the panel agrees with an expert at least as well as
    experts agree with each other."""
    cells: int


def compare_with_experts(
    ref: ReferenceSet,
    pred: dict[CellKey, int],
    items: Iterable[str],
    *,
    seed: int = 0,
    resamples: int = 1000,
) -> KappaComparison | None:
    ids, ph, hh = _item_counts(ref, pred, items)
    if not ids or ph.sum() == 0 or hh.sum() == 0:
        return None
    gen = np.random.default_rng(seed)
    pick = gen.integers(0, len(ids), size=(resamples, len(ids)))
    kp = kappa_counts(ph[pick].sum(axis=1))
    kh = kappa_counts(hh[pick].sum(axis=1))
    p0, h0 = float(kappa_counts(ph.sum(axis=0))), float(kappa_counts(hh.sum(axis=0)))

    def est(point: float, draws: np.ndarray) -> Estimate:
        d = draws[~np.isnan(draws)]
        lo, hi = np.quantile(d, [0.025, 0.975])
        return Estimate(
            value=point, lower=float(lo), upper=float(hi), n=len(ids), method="bootstrap"
        )

    return KappaComparison(
        panel_vs_experts=est(p0, kp),
        experts_vs_experts=est(h0, kh),
        difference=est(p0 - h0, kp - kh),
        cells=int(ph.sum()),
    )


def kappa_vs_consensus(ref: ReferenceSet, pred: dict[CellKey, int], items: set[str]) -> float:
    cm = np.zeros((K, K))
    for (item_id, cid), p in pred.items():
        if item_id not in items:
            continue
        c = ref.consensus(item_id, cid)
        if c is not None:
            cm[p, c] += 1
    return float(kappa_counts(cm)) if cm.sum() else float("nan")


def exact_agreement(ref: ReferenceSet, pred: dict[CellKey, int], items: set[str]) -> float:
    hits = n = 0
    for (item_id, cid), p in pred.items():
        if item_id not in items:
            continue
        c = ref.consensus(item_id, cid)
        if c is not None:
            n += 1
            hits += p == c
    return hits / n if n else float("nan")


def judges_alpha(
    cells: Sequence[PanelCell], judges: Sequence[str], criterion: str | None = None, seed: int = 0
) -> Estimate | None:
    units = [
        [c.raw.get(j) for j in judges]
        for c in cells
        if c.split == "test" and (criterion is None or c.criterion == criterion)
    ]
    return alpha_estimate(units, "ordinal", seed=seed)


def experts_alpha(ref: ReferenceSet, items: set[str], seed: int = 0) -> Estimate | None:
    annot = ref.annotators
    units: list[list[int | None]] = []
    for item_id in sorted(items):
        for cid in ref.criteria:
            got = {h.annotator_id: h.score for h in ref.labels_by_cell.get((item_id, cid), [])}
            units.append([got.get(a) for a in annot])
    return alpha_estimate(units, "ordinal", seed=seed)


# ----------------------------------------------------------------- review queue


class ReviewEntry(Contract):
    item_id: str
    split: Literal["calibration", "test"]
    criteria: list[str]
    reasons: list[str]
    max_spread: float | None
    panel_scores: dict[str, int | None]
    judge_scores: dict[str, dict[str, int]]
    """criterion → judge → raw score."""


class QueueStats(Contract):
    threshold: float
    items: int
    queued_items: int
    queued_cells: int
    test_cells: int
    error_rate_queued: float | None
    """Share of queued test cells where the panel differs from the expert consensus."""
    error_rate_rest: float | None
    errors_caught: float | None
    """Share of all panel errors on the test split that the queue holds."""


def review_queue(cells: Sequence[PanelCell]) -> list[ReviewEntry]:
    by_item: dict[str, list[PanelCell]] = defaultdict(list)
    for c in cells:
        if c.flags:
            by_item[c.item_id].append(c)
    out: list[ReviewEntry] = []
    for item_id, flagged in by_item.items():
        spreads = [c.spread for c in flagged if c.spread is not None]
        out.append(
            ReviewEntry(
                item_id=item_id,
                split=flagged[0].split,
                criteria=[c.criterion for c in flagged],
                reasons=sorted({f for c in flagged for f in c.flags}),
                max_spread=max(spreads) if spreads else None,
                panel_scores={c.criterion: c.panel_score for c in flagged},
                judge_scores={c.criterion: dict(c.raw) for c in flagged},
            )
        )
    out.sort(key=lambda e: (-(e.max_spread or 9.0), e.item_id))
    return out


def queue_stats(cells: Sequence[PanelCell], threshold: float) -> QueueStats:
    test = [c for c in cells if c.split == "test" and c.consensus is not None]
    q = [c for c in test if c.flags]
    rest = [c for c in test if not c.flags]

    def err(cs: list[PanelCell]) -> float | None:
        scored = [c for c in cs if c.panel_score is not None]
        return sum(c.panel_score != c.consensus for c in scored) / len(scored) if scored else None

    errors = [c for c in test if c.panel_score is not None and c.panel_score != c.consensus]
    return QueueStats(
        threshold=threshold,
        items=len({c.item_id for c in cells}),
        queued_items=len({c.item_id for c in cells if c.flags}),
        queued_cells=sum(1 for c in cells if c.flags),
        test_cells=len(test),
        error_rate_queued=err(q),
        error_rate_rest=err(rest),
        errors_caught=(sum(1 for c in errors if c.flags) / len(errors)) if errors else None,
    )
