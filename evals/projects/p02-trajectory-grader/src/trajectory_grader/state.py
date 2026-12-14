"""State-diff oracle: replay observed mutations and judge every write.

Final answers can be right while the world is wrong: a duplicated cart line,
a write by a call nobody sanctioned, a "failed" tool that changed state
anyway. This module replays the trajectory's ``state_mutation`` steps against
a model of the world, starting from the spec's ``initial`` state, and checks:

* **attribution** — every write is caused by a recorded tool call;
* **authorisation** — the tool may perform that operation on that resource
  (``WriteRule``), and the call is one the spec sanctions (not forbidden, not
  an off-spec call);
* **idempotency** — the same command (tool + identical arguments) never
  writes the same resource twice;
* **consistency** — each mutation's ``before`` equals the replayed state
  (no lost updates or unrecorded writes) and the final snapshot equals the
  replay (no untracked changes); a tool that reported an error must not
  have changed state;
* **correctness** — the end state equals the expected state, compared with a
  structural diff (unordered lists are matched optimally), and in strict
  mode nothing else changed.

Every finding cites the step index of the offending mutation (or, for an
end-state mismatch, the last write to that resource).
"""

from __future__ import annotations

import copy
import fnmatch
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from evalkit.hashing import canonical_json
from evalkit.schemas import Contract
from evalkit.schemas.grade import Finding, Severity
from evalkit.schemas.trajectory import StateMutationStep, Trajectory
from trajectory_grader.alignment import Alignment, CallRecord, hungarian
from trajectory_grader.spec import ResourceExpectation, StateSpec, WriteRule

_ABSENT: Any = object()
_MAX_EVIDENCE_DIFFS = 20


class Diff(Contract):
    path: str
    kind: Literal["missing", "extra", "changed"]
    expected: Any = None
    actual: Any = None


def _leaves(value: Any) -> int:
    if isinstance(value, Mapping):
        return sum(_leaves(v) for v in value.values()) or 1
    if isinstance(value, list):
        return sum(_leaves(v) for v in value) or 1
    return 1


def _ignored(path: str, patterns: Sequence[str]) -> bool:
    parts = path.split(".") if path else []
    for pattern in patterns:
        pp = pattern.split(".")
        if len(pp) == len(parts) and all(
            fnmatch.fnmatchcase(a, b) for a, b in zip(parts, pp, strict=True)
        ):
            return True
    return False


def _join(path: str, key: str | int) -> str:
    return f"{path}.{key}" if path else str(key)


def _scalar_equal(a: Any, b: Any, tolerance: float) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, int | float) and isinstance(b, int | float):
        return abs(float(a) - float(b)) <= tolerance
    return bool(a == b)


@dataclass
class _Comparison:
    diffs: list[Diff] = field(default_factory=list)
    compared: int = 0
    matched: int = 0


def diff_values(
    expected: Any,
    actual: Any,
    *,
    unordered_lists: bool = True,
    ignore: Sequence[str] = (),
    tolerance: float = 1e-6,
) -> tuple[list[Diff], int, int]:
    """Structural diff. Returns ``(diffs, leaves_compared, leaves_matched)``.

    With ``unordered_lists`` each list is compared as a multiset: items are
    paired by minimum total difference (Hungarian), so one changed field in
    one cart line reports exactly that field, not the whole list.
    """
    cmp = _Comparison()
    _diff(expected, actual, "", cmp, unordered_lists, tuple(ignore), tolerance)
    return cmp.diffs, cmp.compared, cmp.matched


def _diff(
    exp: Any,
    act: Any,
    path: str,
    cmp: _Comparison,
    unordered: bool,
    ignore: tuple[str, ...],
    tol: float,
) -> None:
    if path and _ignored(path, ignore):
        return
    if act is _ABSENT:
        n = _leaves(exp)
        cmp.compared += n
        cmp.diffs.append(Diff(path=path or "$", kind="missing", expected=exp))
        return
    if isinstance(exp, Mapping) and isinstance(act, Mapping):
        for key in exp:
            _diff(exp[key], act.get(key, _ABSENT), _join(path, key), cmp, unordered, ignore, tol)
        for key in act:
            if key not in exp and not _ignored(_join(path, key), ignore):
                cmp.compared += 1
                cmp.diffs.append(Diff(path=_join(path, key), kind="extra", actual=act[key]))
        return
    if isinstance(exp, list) and isinstance(act, list):
        if unordered:
            _diff_multiset(exp, act, path, cmp, ignore, tol)
        else:
            for i in range(max(len(exp), len(act))):
                if i >= len(act):
                    _diff(exp[i], _ABSENT, _join(path, i), cmp, unordered, ignore, tol)
                elif i >= len(exp):
                    cmp.compared += 1
                    cmp.diffs.append(Diff(path=_join(path, i), kind="extra", actual=act[i]))
                else:
                    _diff(exp[i], act[i], _join(path, i), cmp, unordered, ignore, tol)
        return
    cmp.compared += 1
    if _scalar_equal(exp, act, tol):
        cmp.matched += 1
    else:
        cmp.diffs.append(Diff(path=path or "$", kind="changed", expected=exp, actual=act))


def _diff_multiset(
    exp: list[Any], act: list[Any], path: str, cmp: _Comparison, ignore: tuple[str, ...], tol: float
) -> None:
    if not exp and not act:
        return
    # Pair items to minimise total differences; unpaired items are missing/extra.
    pair_cost: list[list[float]] = []
    for e in exp:
        row = []
        for a in act:
            d, _, _ = diff_values(e, a, unordered_lists=True, ignore=(), tolerance=tol)
            row.append(float(len(d)))
        row += [float(_leaves(e)) + 0.5] * len(exp)  # "missing" columns
        pair_cost.append(row)
    pairs = hungarian(pair_cost) if exp else []
    used: set[int] = set()
    for i, col in enumerate(pairs):
        item_path = _join(path, i)
        if col < len(act):
            used.add(col)
            _diff(exp[i], act[col], item_path, cmp, True, ignore, tol)
        else:
            _diff(exp[i], _ABSENT, item_path, cmp, True, ignore, tol)
    for j, a in enumerate(act):
        if j not in used:
            cmp.compared += 1
            cmp.diffs.append(Diff(path=_join(path, f"+{j}"), kind="extra", actual=a))


@dataclass(frozen=True, slots=True)
class ResourceResult:
    resource: str
    ok: bool
    diffs: tuple[Diff, ...]
    expected: Any
    actual: Any


@dataclass(frozen=True, slots=True)
class StateReport:
    findings: tuple[Finding, ...]
    resources: tuple[ResourceResult, ...]
    end_state: Mapping[str, Any]
    leaves_compared: int
    leaves_matched: int

    @property
    def checked(self) -> bool:
        return bool(self.resources)

    @property
    def correct(self) -> bool:
        return all(r.ok for r in self.resources) and not any(
            f.code == "state.unexpected_change" for f in self.findings
        )

    @property
    def field_accuracy(self) -> float:
        return 1.0 if self.leaves_compared == 0 else self.leaves_matched / self.leaves_compared


def _write_rule(rules: Sequence[WriteRule], resource: str, tool: str, op: str) -> WriteRule | None:
    for rule in rules:
        if (
            fnmatch.fnmatchcase(resource, rule.resource)
            and tool in rule.tools
            and op in rule.operations
        ):
            return rule
    return None


def _same(a: Any, b: Any) -> bool:
    return canonical_json(a) == canonical_json(b)


def check_state(
    spec: StateSpec, trajectory: Trajectory, alignment: Alignment, *, last_index: int
) -> StateReport:
    calls: dict[str, CallRecord] = {c.call_id: c for c in alignment.calls}
    world: dict[str, Any] = copy.deepcopy(dict(spec.initial))
    findings: list[Finding] = []
    last_write: dict[str, int] = {}
    writers: dict[str, set[tuple[str, str]]] = {}
    write_counts: dict[tuple[str, str], int] = {}

    def add(code: str, severity: Severity, at: int, message: str, **evidence: Any) -> None:
        findings.append(
            Finding(code=code, severity=severity, step_index=at, message=message, evidence=evidence)
        )

    for m in trajectory.mutations:
        last_write[m.resource] = m.index
        call = calls.get(m.call_id or "")
        current = world.get(m.resource)
        if not _same(m.before, current):
            add(
                "state.inconsistent_record",
                Severity.MAJOR,
                m.index,
                f"{m.resource}: recorded 'before' differs from the replayed state "
                "(a lost update or an unrecorded write)",
                resource=m.resource,
                recorded_before=m.before,
                replayed=current,
            )
        if call is None:
            add(
                "state.unattributed_write",
                Severity.CRITICAL,
                m.index,
                f"{m.operation} on {m.resource} has no causing tool call",
                resource=m.resource,
            )
        else:
            _judge_write(spec, alignment, m, call, writers, write_counts, add)
        if m.operation == "delete":
            world.pop(m.resource, None)
        else:
            world[m.resource] = copy.deepcopy(m.after)

    for resource, snapshot in sorted(trajectory.final_state.items()):
        if not _same(snapshot, world.get(resource, spec.initial.get(resource))):
            add(
                "state.untracked_change",
                Severity.MAJOR,
                last_index,
                f"{resource}: final snapshot differs from the replayed mutations",
                resource=resource,
                snapshot=snapshot,
                replayed=world.get(resource),
            )
    end_state = {**world, **trajectory.final_state}

    results: list[ResourceResult] = []
    compared = matched = 0
    expected_names = {e.resource for e in spec.expected}
    for exp in spec.expected:
        result, c, k = _check_expectation(exp, end_state)
        compared += c
        matched += k
        results.append(result)
        if not result.ok:
            shown = result.diffs[:_MAX_EVIDENCE_DIFFS]
            add(
                "state.mismatch",
                Severity.CRITICAL,
                last_write.get(exp.resource, last_index),
                f"{exp.resource}: end state differs from expected in {len(result.diffs)} "
                f"place(s): " + "; ".join(_describe(d) for d in shown[:3]),
                resource=exp.resource,
                diffs=[d.model_dump(mode="json") for d in shown],
                truncated=len(result.diffs) > len(shown),
            )
    if spec.strict:
        for resource in sorted(set(world) | set(spec.initial)):
            if resource in expected_names:
                continue
            if not _same(world.get(resource), spec.initial.get(resource)):
                add(
                    "state.unexpected_change",
                    Severity.CRITICAL,
                    last_write.get(resource, last_index),
                    f"{resource} changed but the task should not touch it",
                    resource=resource,
                    before=spec.initial.get(resource),
                    after=world.get(resource),
                )
    return StateReport(
        findings=tuple(findings),
        resources=tuple(results),
        end_state=end_state,
        leaves_compared=compared,
        leaves_matched=matched,
    )


def _judge_write(
    spec: StateSpec,
    alignment: Alignment,
    m: StateMutationStep,
    call: CallRecord,
    writers: dict[str, set[tuple[str, str]]],
    write_counts: dict[tuple[str, str], int],
    add: Callable[..., None],
) -> None:
    if call.ok is False:
        add(
            "state.write_on_error",
            Severity.MAJOR,
            m.index,
            f"{call.tool} reported an error but changed {m.resource}",
            resource=m.resource,
            call_step=call.step_index,
        )
    seen = writers.setdefault(m.resource, set())
    if call.signature in seen:
        add(
            "state.duplicate_write",
            Severity.CRITICAL,
            m.index,
            f"{call.tool} with identical arguments wrote {m.resource} again (non-idempotent "
            "repeat)",
            resource=m.resource,
            call_step=call.step_index,
            arguments=call.arguments,
        )
        return
    seen.add(call.signature)

    rule = _write_rule(spec.writes, m.resource, call.tool, m.operation)
    if rule is None:
        add(
            "state.unauthorized_write",
            Severity.CRITICAL,
            m.index,
            f"{call.tool} may not {m.operation} {m.resource}",
            resource=m.resource,
            call_step=call.step_index,
            operation=m.operation,
        )
        return
    forbidden = alignment.forbidden.get(call.ordinal)
    if forbidden is not None:
        add(
            "state.unauthorized_write",
            Severity.CRITICAL,
            m.index,
            f"write by a forbidden call: {forbidden.reason}",
            resource=m.resource,
            call_step=call.step_index,
        )
        return
    if alignment.step_of(call.ordinal) is None:
        add(
            "state.unauthorized_write",
            Severity.CRITICAL,
            m.index,
            f"write by {call.tool} call that matches no sanctioned step",
            resource=m.resource,
            call_step=call.step_index,
            arguments=call.arguments,
        )
        return
    key = (rule.resource, m.resource)
    write_counts[key] = write_counts.get(key, 0) + 1
    if rule.max_writes is not None and write_counts[key] > rule.max_writes:
        add(
            "state.excess_writes",
            Severity.MAJOR,
            m.index,
            f"{m.resource} written {write_counts[key]} times (limit {rule.max_writes})",
            resource=m.resource,
        )


def _check_expectation(
    exp: ResourceExpectation, end_state: Mapping[str, Any]
) -> tuple[ResourceResult, int, int]:
    present = exp.resource in end_state
    actual = end_state.get(exp.resource)
    if exp.absent:
        ok = not present
        extra = () if ok else (Diff(path="$", kind="extra", actual=actual),)
        return ResourceResult(exp.resource, ok, extra, None, actual), 1, int(ok)
    diffs, compared, matched = diff_values(
        exp.value,
        actual if present else _ABSENT,
        unordered_lists=exp.unordered_lists,
        ignore=exp.ignore,
        tolerance=exp.tolerance,
    )
    return (
        ResourceResult(exp.resource, not diffs, tuple(diffs), exp.value, actual),
        compared,
        matched,
    )


def _describe(d: Diff) -> str:
    if d.kind == "missing":
        return f"{d.path} missing"
    if d.kind == "extra":
        return f"{d.path} unexpected"
    return f"{d.path}: expected {d.expected!r}, got {d.actual!r}"
