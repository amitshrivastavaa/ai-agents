"""Measure and mitigate the three biases a judge panel is known for.

**Position.** Every pairwise judgement is asked twice, once with each reply
first. When the two answers point to the same reply (or both say tie) that is
the verdict; when they disagree the judge was swayed by the order, and the
verdict is a **tie**. The share of inconsistent pairs is the judge's position
bias rate; among them, how often the judge picked whichever reply came first
shows the direction.

**Verbosity.** Measured two ways:

* *probes*: a reply against the same reply padded with filler. The content is
  identical, so preferring the padded copy is a pure length effect. The rate
  is reported with a Wilson interval.
* *length slope*: on pointwise scores, the slope of (judge score − mean expert
  score) on ln(word count), with a bootstrap interval. Experts already mark
  padding down, so an unbiased judge's residual has no slope.

Mitigation is **length-normalised scoring**: when the calibration split shows
a slope whose 95% interval excludes zero, ``slope · (ln words − mean)`` is
subtracted from that judge's scores before calibration. The slope after
correction is reported on the test split.

**Self-preference.** Where a reply's author family is known, the judge's
residual on each reply is taken *relative to its peers*: minus the mean
residual of the other judges that are not of that reply's family. Item effects
(a hard reply, a floor or ceiling on the scale) cancel, and so does another
judge's self-preference. The mean relative residual on the judge's own
family's replies is compared with that on other replies, with a bootstrap
interval of the difference; the judge is flagged when the interval is above
zero. Mitigation is **exclusion**: the judge does not decide on a reply from
its own family, pointwise or pairwise (a pair counts when exactly one reply is
its family's). The policy is ``always`` (exclude every judge on its own
family, whether or not a bias was measured: a bias too small to detect on the
reference set can still matter in production), ``flagged`` (only judges
flagged on the calibration split) or ``never``.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import numpy as np

from evalkit.schemas._base import Contract
from evalkit.schemas.run import Estimate
from evalkit.stats.intervals import wilson_interval
from judge_panel.reference import PairCase, ReferenceSet, RefItem, log_words
from judge_panel.schemas import PairLabel, PointLabel

Preference = Literal["A", "B", "tie"]
ExcludePolicy = Literal["always", "flagged", "never"]


# --------------------------------------------------------------------- position


def swap_verdict(ab: PairLabel | None, ba: PairLabel | None) -> tuple[Preference | None, bool]:
    """``(verdict, consistent)`` from the two orders; one missing order → no verdict."""
    if ab is None or ba is None:
        return None, False
    pa, pb = ab.preferred, ba.preferred
    if pa == pb:
        return pa, True
    return "tie", False


class PositionReport(Contract):
    judge: str
    pairs: int
    inconsistent: int
    rate: Estimate | None
    first_slot_share: float | None
    """Among inconsistent pairs, the share whose two answers lean towards the first-shown
    slot (first counts +1, second −1, tie 0; the sum is positive)."""
    first_chosen: Estimate | None
    """Over every decisive answer in both orders, the share choosing the first-shown reply.
    Each pair is shown both ways, so an order-blind judge sits at 0.5."""
    agreement_single_order: float | None
    """Agreement with the experts using only the A-first answer."""
    agreement_swapped: float | None
    """Agreement with the experts after the swap check (inconsistent → tie)."""


def position_report(
    judge: str,
    pairs: Sequence[PairCase],
    by_order: dict[tuple[str, str], PairLabel],
    ref: ReferenceSet,
) -> PositionReport:
    n = inconsistent = first_both = 0
    single_hits = swap_hits = decisive = first = 0
    for p in pairs:
        ab, ba = by_order.get((p.id, "AB")), by_order.get((p.id, "BA"))
        verdict, consistent = swap_verdict(ab, ba)
        if verdict is None or ab is None or ba is None:
            continue
        n += 1
        for lab in (ab, ba):
            if lab.winner != "tie":
                decisive += 1
                first += lab.winner == "first"
        human = ref.human_preference(p)
        single_hits += ab.preferred == human
        swap_hits += verdict == human
        if not consistent:
            inconsistent += 1
            lean = sum(
                1 if x.winner == "first" else -1 if x.winner == "second" else 0 for x in (ab, ba)
            )
            first_both += lean > 0
    return PositionReport(
        judge=judge,
        pairs=n,
        inconsistent=inconsistent,
        rate=wilson_interval(inconsistent, n) if n else None,
        first_slot_share=first_both / inconsistent if inconsistent else None,
        first_chosen=wilson_interval(first, decisive) if decisive else None,
        agreement_single_order=single_hits / n if n else None,
        agreement_swapped=swap_hits / n if n else None,
    )


# -------------------------------------------------------------------- verbosity


def _slope(x: np.ndarray, y: np.ndarray) -> float:
    xc = x - x.mean()
    den = float((xc * xc).sum())
    return float((xc * (y - y.mean())).sum() / den) if den > 0 else 0.0


def slope_estimate(
    groups: Sequence[str],
    x: Sequence[float],
    y: Sequence[float],
    *,
    seed: int = 0,
    resamples: int = 1000,
) -> Estimate | None:
    """OLS slope of ``y`` on ``x`` with a bootstrap interval resampling ``groups`` (items)."""
    if len(x) < 10:
        return None
    xa, ya = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    keys = sorted(set(groups))
    index = {k: i for i, k in enumerate(keys)}
    gid = np.asarray([index[g] for g in groups])
    members = [np.flatnonzero(gid == i) for i in range(len(keys))]
    point = _slope(xa, ya)
    gen = np.random.default_rng(seed)
    draws = np.empty(resamples)
    for r in range(resamples):
        pick = gen.integers(0, len(keys), size=len(keys))
        idx = np.concatenate([members[i] for i in pick])
        draws[r] = _slope(xa[idx], ya[idx])
    lo, hi = np.quantile(draws, [0.025, 0.975])
    return Estimate(value=point, lower=float(lo), upper=float(hi), n=len(keys), method="bootstrap")


class VerbosityReport(Contract):
    judge: str
    probes: int
    prefers_padded: Estimate | None
    prefers_concise: float | None
    slope: Estimate | None
    """Residual slope per unit ln(words), calibration split."""
    corrected: bool
    correction_slope: float
    slope_after: Estimate | None
    """Residual slope on the test split after correction."""
    mean_log_words: float


def probe_preferences(
    probes: Sequence[PairCase],
    verdicts: dict[str, Preference],
    ref: ReferenceSet,
) -> tuple[int, int, int]:
    """``(n, prefers padded, prefers concise)`` over probes with a verdict."""
    n = padded = concise = 0
    for p in probes:
        v = verdicts.get(p.id)
        if v is None:
            continue
        n += 1
        longer = "A" if ref.by_id[p.a].words > ref.by_id[p.b].words else "B"
        if v == longer:
            padded += 1
        elif v != "tie":
            concise += 1
    return n, padded, concise


def residuals(
    labels: Sequence[PointLabel],
    ref: ReferenceSet,
    items: set[str],
    adjust: dict[tuple[str, str], float] | None = None,
) -> tuple[list[str], list[float], list[float]]:
    """``(item ids, ln words, judge − mean expert)`` for the judge's labels on ``items``."""
    g: list[str] = []
    x: list[float] = []
    y: list[float] = []
    for lab in labels:
        if lab.item_id not in items:
            continue
        hm = ref.human_mean(lab.item_id, lab.criterion)
        if hm is None:
            continue
        score = adjust[(lab.item_id, lab.criterion)] if adjust else float(lab.score)
        g.append(lab.item_id)
        x.append(log_words(ref.by_id[lab.item_id]))
        y.append(score - hm)
    return g, x, y


# -------------------------------------------------------------- self-preference


class SelfPreferenceReport(Contract):
    judge: str
    family: str
    own_items: int
    other_items: int
    own_residual: float | None
    other_residual: float | None
    delta: Estimate | None
    """Own-family minus other residual: > 0 means the judge favours its own family."""
    flagged: bool


def item_residuals(labels: Sequence[PointLabel], ref: ReferenceSet) -> dict[str, float]:
    """Per reply: the judge's mean (score − mean expert score) over criteria."""
    acc: dict[str, list[float]] = {}
    for lab in labels:
        hm = ref.human_mean(lab.item_id, lab.criterion)
        if hm is not None:
            acc.setdefault(lab.item_id, []).append(lab.score - hm)
    return {k: float(np.mean(v)) for k, v in acc.items()}


def peer_baseline(
    judge: str,
    residuals_by_judge: dict[str, dict[str, float]],
    families: dict[str, str],
    ref: ReferenceSet,
) -> dict[str, float]:
    """Per reply: the mean residual of the *other* judges not of that reply's family."""
    out: dict[str, float] = {}
    for item_id in residuals_by_judge.get(judge, {}):
        author = ref.by_id[item_id].author
        peers = [
            res[item_id]
            for j, res in residuals_by_judge.items()
            if j != judge and families[j] != author and item_id in res
        ]
        if peers:
            out[item_id] = float(np.mean(peers))
    return out


def self_preference_report(
    judge: str,
    family: str,
    labels: Sequence[PointLabel],
    ref: ReferenceSet,
    *,
    seed: int = 0,
    resamples: int = 1000,
    baseline: dict[str, float] | None = None,
    items: set[str] | None = None,
) -> SelfPreferenceReport:
    """``baseline`` (from :func:`peer_baseline`) makes residuals relative to the peers;
    without it (a panel of one) they are relative to the experts only."""
    per_item: dict[str, list[float]] = {}
    for item_id, res in item_residuals(labels, ref).items():
        if ref.by_id[item_id].author is None or (items is not None and item_id not in items):
            continue
        if baseline is not None:
            if item_id not in baseline:
                continue
            res -= baseline[item_id]
        per_item[item_id] = [res]
    own = [float(np.mean(v)) for k, v in per_item.items() if ref.by_id[k].author == family]
    other = [float(np.mean(v)) for k, v in per_item.items() if ref.by_id[k].author != family]
    if len(own) < 5 or len(other) < 5:
        return SelfPreferenceReport(
            judge=judge,
            family=family,
            own_items=len(own),
            other_items=len(other),
            own_residual=float(np.mean(own)) if own else None,
            other_residual=float(np.mean(other)) if other else None,
            delta=None,
            flagged=False,
        )
    a, b = np.asarray(own), np.asarray(other)
    gen = np.random.default_rng(seed)
    draws = np.array(
        [gen.choice(a, a.size).mean() - gen.choice(b, b.size).mean() for _ in range(resamples)]
    )
    lo, hi = np.quantile(draws, [0.025, 0.975])
    delta = Estimate(
        value=float(a.mean() - b.mean()),
        lower=float(lo),
        upper=float(hi),
        n=a.size + b.size,
        method="bootstrap",
    )
    return SelfPreferenceReport(
        judge=judge,
        family=family,
        own_items=a.size,
        other_items=b.size,
        own_residual=float(a.mean()),
        other_residual=float(b.mean()),
        delta=delta,
        flagged=delta.lower > 0,
    )


def excluded(judge_family: str, item: RefItem, active: bool = True) -> bool:
    return active and item.author is not None and item.author == judge_family


def excluded_from_pair(judge_family: str, a: RefItem, b: RefItem, active: bool = True) -> bool:
    return excluded(judge_family, a, active) != excluded(judge_family, b, active)
