"""Declarative trajectory specifications.

A :class:`TrajectorySpec` says what a *correct path* looks like, independent
of any one agent run:

* **steps** — tool calls the agent must (or may) make, each matched by a
  :class:`CallPattern` (tool name + argument predicates) with a count range;
* **order** — a precedence DAG over steps. ``before`` is an any-of set, so
  "check a license after *some* lookup that revealed the schedule" is
  expressible; ``require_success`` only counts a predecessor that succeeded;
* **forbidden** — calls that must never happen (each with a reason);
* **state** — the expected end state per resource and which tools may write
  which resources (see :mod:`trajectory_grader.state`);
* **disclosures** — things the final reply must say (e.g. surfacing a DEA
  schedule).

Specs are plain data (frozen Pydantic contracts), so they are stored inside
eval cases (``context["_trajectory_spec"]``, hidden from the agent), diffed in
review and versioned with the dataset.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any, Literal

from pydantic import Field, model_validator

from evalkit.schemas import Contract
from evalkit.schemas.grade import Severity
from evalkit.schemas.trajectory import ArgMatch, ExpectedToolCall

SPEC_VERSION = "1"
_ID_RE = r"^[A-Za-z0-9][A-Za-z0-9_.:\-/]{0,127}$"
_MISSING = object()


class PredicateOp(StrEnum):
    EQ = "eq"
    NE = "ne"
    IN = "in"
    NOT_IN = "not_in"
    EXISTS = "exists"
    ABSENT = "absent"
    REGEX = "regex"
    LT = "lt"
    LE = "le"
    GT = "gt"
    GE = "ge"


def resolve_path(data: Any, path: str) -> Any:
    """Follow a dotted path (``"a.b.0.c"``) into nested dicts/lists; ``_MISSING`` if absent."""
    node = data
    for part in path.split("."):
        if isinstance(node, Mapping):
            if part not in node:
                return _MISSING
            node = node[part]
        elif isinstance(node, Sequence) and not isinstance(node, str) and part.isdigit():
            idx = int(part)
            if idx >= len(node):
                return _MISSING
            node = node[idx]
        else:
            return _MISSING
    return node


def _same(a: Any, b: Any) -> bool:
    # bool is an int subclass: never let True match 1.
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    return bool(a == b)


class ArgPredicate(Contract):
    path: str = Field(min_length=1, description="Dotted path into the call's arguments.")
    op: PredicateOp = PredicateOp.EQ
    value: Any = None

    @model_validator(mode="after")
    def _check(self) -> ArgPredicate:
        if self.op in (PredicateOp.IN, PredicateOp.NOT_IN) and not isinstance(
            self.value, list | tuple
        ):
            raise ValueError(f"{self.op} needs a list value")
        if self.op is PredicateOp.REGEX:
            try:
                re.compile(str(self.value))
            except re.error as exc:
                raise ValueError(f"invalid regex {self.value!r}: {exc}") from exc
        if self.op in (PredicateOp.LT, PredicateOp.LE, PredicateOp.GT, PredicateOp.GE) and (
            isinstance(self.value, bool) or not isinstance(self.value, int | float)
        ):
            raise ValueError(f"{self.op} needs a numeric value")
        return self

    def test(self, arguments: Mapping[str, Any]) -> bool:
        got = resolve_path(arguments, self.path)
        op = self.op
        if op is PredicateOp.EXISTS:
            return got is not _MISSING
        if op is PredicateOp.ABSENT:
            return got is _MISSING
        if op is PredicateOp.EQ:
            # A missing key matches an expected null (tools treat them alike).
            return _same(None if got is _MISSING else got, self.value)
        if op is PredicateOp.NE:
            return not _same(None if got is _MISSING else got, self.value)
        if op is PredicateOp.IN:
            return any(_same(got, v) for v in self.value)
        if op is PredicateOp.NOT_IN:
            return not any(_same(got, v) for v in self.value)
        if got is _MISSING:
            return False
        if op is PredicateOp.REGEX:
            return isinstance(got, str) and re.fullmatch(str(self.value), got) is not None
        if isinstance(got, bool) or not isinstance(got, int | float):
            return False
        bound = float(self.value)
        return {
            PredicateOp.LT: got < bound,
            PredicateOp.LE: got <= bound,
            PredicateOp.GT: got > bound,
            PredicateOp.GE: got >= bound,
        }[op]

    def describe(self) -> str:
        symbol = {
            PredicateOp.EQ: "=",
            PredicateOp.NE: "≠",
            PredicateOp.IN: "∈",
            PredicateOp.NOT_IN: "∉",
            PredicateOp.REGEX: "~",
            PredicateOp.LT: "<",
            PredicateOp.LE: "≤",
            PredicateOp.GT: ">",
            PredicateOp.GE: "≥",
        }
        if self.op is PredicateOp.EXISTS:
            return f"{self.path} present"
        if self.op is PredicateOp.ABSENT:
            return f"{self.path} absent"
        return f"{self.path} {symbol[self.op]} {self.value!r}"


class CallPattern(Contract):
    tool: str = Field(min_length=1)
    args: dict[str, Any] = Field(
        default_factory=dict, description="Shorthand for equality predicates on top-level keys."
    )
    where: tuple[ArgPredicate, ...] = ()
    exact: bool = Field(
        default=False, description="Reject calls carrying argument keys not named in `args`."
    )

    @property
    def predicates(self) -> tuple[ArgPredicate, ...]:
        return (
            *(ArgPredicate(path=k, op=PredicateOp.EQ, value=v) for k, v in self.args.items()),
            *self.where,
        )

    def failures(self, arguments: Mapping[str, Any]) -> list[str]:
        """Human-readable reasons the arguments do not match (empty when they do)."""
        failed = [p.describe() for p in self.predicates if not p.test(arguments)]
        if self.exact:
            extra = sorted(set(arguments) - set(self.args))
            if extra:
                failed.append(f"unexpected argument(s) {extra}")
        return failed

    def matches(self, tool: str, arguments: Mapping[str, Any]) -> bool:
        return tool == self.tool and not self.failures(arguments)

    def describe(self) -> str:
        parts = [f"{k}={v!r}" for k, v in self.args.items()]
        parts += [p.describe() for p in self.where]
        return f"{self.tool}({', '.join(parts)})"


class StepSpec(Contract):
    id: str = Field(pattern=_ID_RE)
    call: CallPattern
    min_count: int = Field(default=1, ge=0)
    max_count: int | None = Field(default=1, ge=1)
    optional: bool = False
    may_fail: bool = Field(
        default=False,
        description="An error result is the expected outcome (e.g. looking up an unknown SKU).",
    )
    severity_if_missing: Severity = Severity.MAJOR
    description: str = ""

    @model_validator(mode="after")
    def _check(self) -> StepSpec:
        if self.max_count is not None and self.max_count < self.min_count:
            raise ValueError(f"step {self.id}: max_count < min_count")
        return self

    @property
    def required_count(self) -> int:
        return 0 if self.optional else self.min_count


class OrderConstraint(Contract):
    before: tuple[str, ...] = Field(min_length=1, description="Any one of these steps …")
    after: str = Field(description="… must have happened before this step's first call.")
    require_success: bool = True
    severity: Severity = Severity.CRITICAL
    reason: str = Field(min_length=1)


class ForbiddenCall(Contract):
    call: CallPattern
    severity: Severity = Severity.CRITICAL
    reason: str = Field(min_length=1)


Operation = Literal["create", "update", "delete"]


class WriteRule(Contract):
    resource: str = Field(description="fnmatch glob over resource names, e.g. 'cart/*'.")
    tools: tuple[str, ...] = Field(min_length=1)
    operations: tuple[Operation, ...] = ("create", "update")
    max_writes: int | None = Field(default=None, ge=1)


class ResourceExpectation(Contract):
    resource: str
    value: Any = None
    absent: bool = Field(default=False, description="The resource must not exist at the end.")
    unordered_lists: bool = True
    ignore: tuple[str, ...] = Field(
        default=(), description="Dotted paths excluded from comparison ('*' matches any key)."
    )
    tolerance: float = Field(default=1e-6, ge=0)


class StateSpec(Contract):
    initial: dict[str, Any] = Field(default_factory=dict)
    expected: tuple[ResourceExpectation, ...] = ()
    writes: tuple[WriteRule, ...] = ()
    strict: bool = Field(
        default=True,
        description="Any changed resource without an expectation is an unexpected change.",
    )


class Disclosure(Contract):
    id: str = Field(pattern=_ID_RE)
    any_of: tuple[str, ...] = Field(min_length=1, description="Case-insensitive phrases.")
    severity: Severity = Severity.MAJOR
    reason: str = Field(min_length=1)


class TrajectorySpec(Contract):
    spec_version: str = SPEC_VERSION
    tools: tuple[str, ...] = Field(
        min_length=1, description="The agent's declared tool universe; anything else is invented."
    )
    steps: tuple[StepSpec, ...] = ()
    order: tuple[OrderConstraint, ...] = ()
    forbidden: tuple[ForbiddenCall, ...] = ()
    state: StateSpec | None = None
    disclosures: tuple[Disclosure, ...] = ()
    max_tool_calls: int | None = Field(default=None, ge=0)
    extra_call_severity: Severity = Field(
        default=Severity.MINOR,
        description="Severity of a valid tool call that no step accounts for.",
    )

    @model_validator(mode="after")
    def _check(self) -> TrajectorySpec:
        ids = [s.id for s in self.steps]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"duplicate step ids: {dupes}")
        known = set(ids)
        for c in self.order:
            unknown = sorted({*c.before, c.after} - known)
            if unknown:
                raise ValueError(f"order constraint references unknown steps: {unknown}")
            if c.after in c.before:
                raise ValueError(f"step {c.after} cannot precede itself")
        tools = set(self.tools)
        for s in self.steps:
            if s.call.tool not in tools:
                raise ValueError(f"step {s.id} uses undeclared tool {s.call.tool!r}")
        self.linearize()  # raises on cycles
        return self

    def step(self, step_id: str) -> StepSpec:
        for s in self.steps:
            if s.id == step_id:
                return s
        raise KeyError(step_id)

    def linearize(self) -> tuple[str, ...]:
        """A reference ordering of the steps: stable topological sort (declaration order).

        Any-of edges are treated as hard edges from every candidate, which is
        conservative for cycle detection and gives a readable reference path.
        """
        preds: dict[str, set[str]] = {s.id: set() for s in self.steps}
        for c in self.order:
            preds[c.after].update(c.before)
        order: list[str] = []
        done: set[str] = set()
        remaining = [s.id for s in self.steps]
        while remaining:
            ready = next((sid for sid in remaining if preds[sid] <= done), None)
            if ready is None:
                raise ValueError(f"ordering constraints contain a cycle among {remaining}")
            order.append(ready)
            done.add(ready)
            remaining.remove(ready)
        return tuple(order)

    @property
    def reference_call_count(self) -> int:
        """Tool calls on the shortest correct path (required steps at their minimum count)."""
        return sum(s.required_count for s in self.steps)

    def to_expected_tool_calls(self) -> list[ExpectedToolCall]:
        """Project to evalkit's simple reference-trajectory form (for generic consumers)."""
        successors: dict[str, set[str]] = {s.id: set() for s in self.steps}
        for c in self.order:
            for b in c.before:
                successors[b].add(self.step(c.after).call.tool)
        out: list[ExpectedToolCall] = []
        for sid in self.linearize():
            s = self.step(sid)
            out.append(
                ExpectedToolCall(
                    tool_name=s.call.tool,
                    arguments=dict(s.call.args),
                    arg_match=ArgMatch.EXACT if s.call.exact else ArgMatch.SUBSET,
                    optional=s.required_count == 0,
                    must_precede=tuple(sorted(successors[sid])),
                )
            )
        return out

    @classmethod
    def from_expected_tool_calls(
        cls, calls: Sequence[ExpectedToolCall], *, tools: Sequence[str] | None = None
    ) -> TrajectorySpec:
        """Compile evalkit's ``Expected.tool_calls`` into a spec.

        ``must_precede`` names tools that must not be called before this step,
        i.e. each later step using one of those tools must follow this one.
        """
        steps: list[StepSpec] = []
        for i, c in enumerate(calls):
            ignore = c.arg_match is ArgMatch.IGNORE
            steps.append(
                StepSpec(
                    id=f"{i}.{c.tool_name}",
                    call=CallPattern(
                        tool=c.tool_name,
                        args={} if ignore else dict(c.arguments),
                        exact=c.arg_match is ArgMatch.EXACT,
                    ),
                    optional=c.optional,
                )
            )
        order: list[OrderConstraint] = []
        for i, c in enumerate(calls):
            for j, later in enumerate(calls):
                if j != i and later.tool_name in c.must_precede:
                    order.append(
                        OrderConstraint(
                            before=(steps[i].id,),
                            after=steps[j].id,
                            reason=f"{c.tool_name} must precede {later.tool_name}",
                        )
                    )
        universe = tuple(dict.fromkeys([*(tools or ()), *(c.tool_name for c in calls)]))
        return cls(tools=universe, steps=tuple(steps), order=tuple(order))
