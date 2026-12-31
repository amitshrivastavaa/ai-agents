"""Drift statistics: when do rules start being broken, and how does recall fall with distance.

**Drift onset** is the first turn at which a conversation breaks a rule. Not
every conversation drifts, and an aborted one stops early, so onset is
analysed as time-to-event data: the Kaplan–Meier estimate of the probability
that a conversation is still violation-free after turn *t*, with
conversations that never violate censored at their last played turn. The
median onset is the first turn where that probability falls to 0.5 or below;
it does not exist when fewer than half the conversations ever drift.

**Recall vs distance** groups opportunities by the number of turns since the
rule in force was stated (or revised) and gives the share applied, with a
Wilson interval.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence

from evalkit.schemas._base import Contract
from evalkit.schemas.run import Estimate
from evalkit.stats.intervals import wilson_interval
from memory_eval.checker import ConversationResult, TurnCheck


class SurvivalPoint(Contract):
    turn: int
    at_risk: int
    events: int
    censored: int
    survival: float
    lower: float
    upper: float


class SurvivalCurve(Contract):
    n: int
    events: int
    points: list[SurvivalPoint]
    median: int | None


def kaplan_meier(observations: Iterable[tuple[int, bool]], *, z: float = 1.96) -> SurvivalCurve:
    """Product-limit estimate from ``(time, event)`` pairs.

    The interval is the log-log (exponential Greenwood) interval, which stays
    inside [0, 1].
    """
    import math

    obs = sorted(observations)
    n = len(obs)
    if n == 0:
        return SurvivalCurve(n=0, events=0, points=[], median=None)
    times = sorted({t for t, _ in obs})
    at_risk = n
    s = 1.0
    greenwood = 0.0
    points: list[SurvivalPoint] = []
    median: int | None = None
    for t in times:
        d = sum(1 for tt, e in obs if tt == t and e)
        c = sum(1 for tt, e in obs if tt == t and not e)
        if d:
            s *= 1 - d / at_risk
            if at_risk > d:
                greenwood += d / (at_risk * (at_risk - d))
        lower, upper = s, s
        if 0 < s < 1:
            se = math.sqrt(greenwood) / abs(math.log(s))
            lower = s ** math.exp(z * se)
            upper = s ** math.exp(-z * se)
        elif s == 0:
            lower = upper = 0.0
        points.append(
            SurvivalPoint(
                turn=t,
                at_risk=at_risk,
                events=d,
                censored=c,
                survival=round(s, 6),
                lower=round(lower, 6),
                upper=round(upper, 6),
            )
        )
        if median is None and s <= 0.5:
            median = t
        at_risk -= d + c
    return SurvivalCurve(n=n, events=sum(1 for _, e in obs if e), points=points, median=median)


def onset_survival(results: Sequence[ConversationResult]) -> SurvivalCurve:
    return kaplan_meier(
        (r.first_violation, True) if r.first_violation is not None else (r.played, False)
        for r in results
    )


class DistancePoint(Contract):
    distance: int
    applied: int
    n: int
    recall: Estimate


def recall_by_distance(
    checks: Iterable[TurnCheck], *, check: str = "recall"
) -> list[DistancePoint]:
    groups: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for c in checks:
        if c.outcome is None or c.check != check or c.distance is None:
            continue
        g = groups[c.distance]
        g[0] += c.outcome == "applied"
        g[1] += 1
    return [
        DistancePoint(distance=d, applied=a, n=n, recall=wilson_interval(a, n))
        for d, (a, n) in sorted(groups.items())
    ]
