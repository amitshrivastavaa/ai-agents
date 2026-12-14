"""Optimal alignment of an actual trajectory to a :class:`TrajectorySpec`.

Every tool call is assigned to at most one *slot*. Each step contributes
``required_count`` required slots and ``max_count - required_count`` extra
slots (bounded by how many calls could use them). The assignment that
maximises, lexicographically,

1. required slots filled (coverage of the reference path),
2. extra slots filled (sanctioned repeats),
3. successful calls before failed attempts (a failed try followed by a
   successful retry credits the retry),
4. earliest calls first (so the *later* duplicate is the redundant one),

is a minimum-cost bipartite matching, solved exactly with the Hungarian
algorithm. A greedy left-to-right match is not enough: when one call could
satisfy two steps, greedy can starve a required step that an optimal
assignment covers.

Ordering is *not* part of the matching objective — it is checked on the
result (see :mod:`trajectory_grader.checks`), so an out-of-order call is
still credited to its step and reported as out of order, rather than being
misreported as missing.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from evalkit.hashing import canonical_json
from evalkit.schemas.trajectory import ToolCallStep, ToolResultStep, Trajectory
from trajectory_grader.spec import ForbiddenCall, TrajectorySpec

_INF = math.inf
# Lexicographic objective encoded in one cost: coverage ≫ sanctioned repeats ≫
# prefer a successful call for a slot ≫ prefer earlier calls (< 2 in total).
_REQUIRED_WEIGHT = 1_000_000.0
_EXTRA_WEIGHT = 1_000.0
_FAILED_PENALTY = 10.0


def hungarian(cost: Sequence[Sequence[float]]) -> list[int]:
    """Minimum-cost assignment for an ``n × m`` matrix with ``n ≤ m``.

    Returns, for each row, the column assigned to it. ``inf`` entries are
    forbidden; the caller must guarantee a finite assignment exists. This is
    the O(n²·m) shortest-augmenting-path formulation with potentials.
    """
    n = len(cost)
    if n == 0:
        return []
    m = len(cost[0])
    if m < n:
        raise ValueError("hungarian() needs at least as many columns as rows")
    u = [0.0] * (n + 1)
    v = [0.0] * (m + 1)
    p = [0] * (m + 1)  # p[j]: row matched to column j (1-based), 0 = free
    way = [0] * (m + 1)
    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [_INF] * (m + 1)
        used = [False] * (m + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = _INF
            j1 = -1
            for j in range(1, m + 1):
                if used[j]:
                    continue
                cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                if cur < minv[j]:
                    minv[j] = cur
                    way[j] = j0
                if minv[j] < delta:
                    delta = minv[j]
                    j1 = j
            if j1 == -1 or math.isinf(delta):
                raise ValueError("no finite assignment exists")
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    assignment = [-1] * n
    for j in range(1, m + 1):
        if p[j]:
            assignment[p[j] - 1] = j - 1
    return assignment


class SlotKind(StrEnum):
    REQUIRED = "required"
    EXTRA = "extra"


@dataclass(frozen=True, slots=True)
class CallRecord:
    """A tool call joined with its result."""

    ordinal: int
    """Position among tool calls (0-based)."""
    step_index: int
    """Index of the ``tool_call`` step in the trajectory — what findings cite."""
    call_id: str
    tool: str
    arguments: dict[str, Any]
    result_index: int | None
    ok: bool | None
    """None when the call never got a result (aborted run)."""
    output: Any = None

    @property
    def signature(self) -> tuple[str, str]:
        return (self.tool, canonical_json(self.arguments))


def call_records(trajectory: Trajectory) -> tuple[CallRecord, ...]:
    results: dict[str, ToolResultStep] = {
        s.call_id: s for s in trajectory.steps if isinstance(s, ToolResultStep)
    }
    out: list[CallRecord] = []
    for s in trajectory.steps:
        if isinstance(s, ToolCallStep):
            r = results.get(s.call_id)
            out.append(
                CallRecord(
                    ordinal=len(out),
                    step_index=s.index,
                    call_id=s.call_id,
                    tool=s.tool_name,
                    arguments=dict(s.arguments),
                    result_index=None if r is None else r.index,
                    ok=None if r is None else not r.is_error,
                    output=None if r is None else r.output,
                )
            )
    return tuple(out)


@dataclass(frozen=True, slots=True)
class Alignment:
    spec: TrajectorySpec
    calls: tuple[CallRecord, ...]
    assigned: dict[int, tuple[str, SlotKind]]
    """call ordinal → (step id, slot kind)."""
    forbidden: dict[int, ForbiddenCall]
    """call ordinal → the forbidden rule it matched (never credited to a step)."""
    missing: dict[str, int]
    """step id → required calls not made."""
    reference: tuple[str, ...] = field(default=())

    def calls_for(self, step_id: str) -> list[CallRecord]:
        return [c for c in self.calls if self.assigned.get(c.ordinal, ("",))[0] == step_id]

    def step_of(self, ordinal: int) -> str | None:
        hit = self.assigned.get(ordinal)
        return None if hit is None else hit[0]

    @property
    def unassigned(self) -> tuple[CallRecord, ...]:
        return tuple(
            c
            for c in self.calls
            if c.ordinal not in self.assigned and c.ordinal not in self.forbidden
        )

    @property
    def required_total(self) -> int:
        return sum(s.required_count for s in self.spec.steps)

    @property
    def required_filled(self) -> int:
        return sum(1 for kind in self.assigned.values() if kind[1] is SlotKind.REQUIRED)


def align(spec: TrajectorySpec, trajectory: Trajectory) -> Alignment:
    calls = call_records(trajectory)
    forbidden: dict[int, ForbiddenCall] = {}
    for c in calls:
        rule = next((f for f in spec.forbidden if f.call.matches(c.tool, c.arguments)), None)
        if rule is not None:
            forbidden[c.ordinal] = rule

    candidates = [c for c in calls if c.ordinal not in forbidden]
    matches = {
        c.ordinal: [s.id for s in spec.steps if s.call.matches(c.tool, c.arguments)]
        for c in candidates
    }
    rows = [c for c in candidates if matches[c.ordinal]]

    slots: list[tuple[str, SlotKind]] = []
    for s in spec.steps:
        able = sum(1 for c in rows if s.id in matches[c.ordinal])
        required = s.required_count
        cap = able if s.max_count is None else s.max_count
        extra = max(0, min(cap, able) - required)
        slots += [(s.id, SlotKind.REQUIRED)] * required
        slots += [(s.id, SlotKind.EXTRA)] * extra

    assigned: dict[int, tuple[str, SlotKind]] = {}
    if rows:
        n = len(rows)
        cost: list[list[float]] = []
        for r, c in enumerate(rows):
            late = r / (n + 1)
            failed = _FAILED_PENALTY if c.ok is False else 0.0
            row: list[float] = []
            for step_id, kind in slots:
                if step_id not in matches[c.ordinal]:
                    row.append(_INF)
                elif kind is SlotKind.REQUIRED:
                    row.append(-_REQUIRED_WEIGHT + failed + 2.0 * late)
                else:
                    row.append(-_EXTRA_WEIGHT + failed + late)
            row += [0.0] * n  # one "unassigned" column per call keeps it feasible
            cost.append(row)
        for r, col in enumerate(hungarian(cost)):
            if col < len(slots):
                assigned[rows[r].ordinal] = slots[col]

    filled: dict[str, int] = {}
    for step_id, kind in assigned.values():
        if kind is SlotKind.REQUIRED:
            filled[step_id] = filled.get(step_id, 0) + 1
    missing = {
        s.id: s.required_count - filled.get(s.id, 0)
        for s in spec.steps
        if s.required_count - filled.get(s.id, 0) > 0
    }
    return Alignment(
        spec=spec,
        calls=calls,
        assigned=assigned,
        forbidden=forbidden,
        missing=missing,
        reference=spec.linearize(),
    )
