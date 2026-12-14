"""Path rules: what an agent did with its tools, judged against the spec.

Every rule emits :class:`~evalkit.schemas.grade.Finding`\\ s with a stable
``code`` and the trajectory ``step_index`` they are about, so a grade can be
explained call by call. The rule library:

========================  ==========  ==========================================
code                      severity    meaning
========================  ==========  ==========================================
tool.unknown              critical    called a tool the agent does not have
tool.forbidden            per rule    called something the spec forbids
tool.missing_required     per step    a required step never happened
tool.precondition_missing per rule    a step ran with none of its preconditions
tool.out_of_order         per rule    a step ran before its precondition
tool.wrong_arguments      major       right tool, arguments match no step
tool.unexpected           per spec    a valid tool the task does not need
tool.redundant            minor       repeated a step that already succeeded
tool.retry                info        retried after a failed attempt
tool.error_unrecovered    major       every attempt at a step failed
budget.exceeded           major       more tool calls than the budget allows
agent.error               major       the agent recorded an error step
trajectory.aborted        critical    the run did not finish
reply.missing_disclosure  per rule    the reply omits a required statement
========================  ==========  ==========================================

State rules live in :mod:`trajectory_grader.state`; answer correctness is
graded by :mod:`evalkit.grading`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from evalkit.schemas.grade import Finding, Severity
from evalkit.schemas.trajectory import ErrorStep, MessageStep, Trajectory
from trajectory_grader.alignment import Alignment, CallRecord, SlotKind
from trajectory_grader.spec import OrderConstraint, TrajectorySpec


class CallStatus(StrEnum):
    MATCHED = "matched"
    EXTRA = "extra"
    """Credited to an extra (sanctioned repeat) slot."""
    RETRY = "retry"
    REDUNDANT = "redundant"
    FORBIDDEN = "forbidden"
    UNKNOWN_TOOL = "unknown_tool"
    WRONG_ARGUMENTS = "wrong_arguments"
    UNEXPECTED = "unexpected"


@dataclass(frozen=True, slots=True)
class PathReport:
    findings: tuple[Finding, ...]
    statuses: Mapping[int, CallStatus]
    """call ordinal → how the call was judged."""
    order_applicable: int
    order_satisfied: int
    step_recall: float
    step_precision: float
    step_efficiency: float

    @property
    def tool_order_accuracy(self) -> float:
        if self.order_applicable == 0:
            return 1.0
        return self.order_satisfied / self.order_applicable


def last_assistant_index(trajectory: Trajectory) -> int:
    for step in reversed(trajectory.steps):
        if isinstance(step, MessageStep) and step.role == "assistant":
            return step.index
    return trajectory.steps[-1].index if trajectory.steps else 0


def final_reply_text(trajectory: Trajectory) -> str:
    out = trajectory.final_output
    if isinstance(out, Mapping) and isinstance(out.get("reply"), str):
        return str(out["reply"])
    if isinstance(out, str):
        return out
    for step in reversed(trajectory.steps):
        if isinstance(step, MessageStep) and step.role == "assistant" and step.content:
            return step.content
    return ""


class _Findings:
    def __init__(self) -> None:
        self.items: list[Finding] = []

    def add(self, code: str, severity: Severity, at: int, message: str, **evidence: Any) -> None:
        self.items.append(
            Finding(code=code, severity=severity, step_index=at, message=message, evidence=evidence)
        )


def check_path(spec: TrajectorySpec, trajectory: Trajectory, alignment: Alignment) -> PathReport:
    out = _Findings()
    end = last_assistant_index(trajectory)
    calls = alignment.calls
    statuses = _classify_calls(spec, alignment, out)

    # Missing required steps: cite where the step was due (the first call that
    # depends on it), or the end of the run.
    for step_id, count in sorted(alignment.missing.items()):
        step = spec.step(step_id)
        due = _first_dependent_call(spec, alignment, step_id)
        out.add(
            "tool.missing_required",
            step.severity_if_missing,
            due if due is not None else end,
            f"required step {step_id} never ran: expected {step.call.describe()}"
            + (f" ×{count}" if count > 1 else ""),
            step=step_id,
            missing=count,
            description=step.description,
        )

    applicable = satisfied = 0
    for constraint in spec.order:
        verdict = _check_order(spec, alignment, constraint, out)
        if verdict is not None:
            applicable += 1
            satisfied += int(verdict)

    for step in spec.steps:
        if step.may_fail:
            continue
        attempts = [
            c
            for c in calls
            if c.ordinal not in alignment.forbidden and step.call.matches(c.tool, c.arguments)
        ]
        if attempts and all(c.ok is False for c in attempts):
            last = attempts[-1]
            out.add(
                "tool.error_unrecovered",
                Severity.MAJOR,
                last.step_index,
                f"every attempt at {step.id} failed ({len(attempts)}) and the run carried on",
                step=step.id,
                attempts=[c.step_index for c in attempts],
                error=_error_text(last.output),
            )

    if spec.max_tool_calls is not None and len(calls) > spec.max_tool_calls:
        over = calls[spec.max_tool_calls]
        out.add(
            "budget.exceeded",
            Severity.MAJOR,
            over.step_index,
            f"{len(calls)} tool calls exceed the budget of {spec.max_tool_calls}",
            calls=len(calls),
            budget=spec.max_tool_calls,
        )

    for t_step in trajectory.steps:
        if isinstance(t_step, ErrorStep):
            out.add(
                "agent.error",
                Severity.MAJOR if t_step.recoverable else Severity.CRITICAL,
                t_step.index,
                f"{t_step.error_type}: {t_step.message}",
                error_type=t_step.error_type,
                recoverable=t_step.recoverable,
            )
    if trajectory.aborted:
        out.add(
            "trajectory.aborted",
            Severity.CRITICAL,
            trajectory.steps[-1].index if trajectory.steps else 0,
            f"run aborted: {trajectory.abort_reason or 'no reason recorded'}",
        )

    reply = final_reply_text(trajectory).casefold()
    for d in spec.disclosures:
        if not any(phrase.casefold() in reply for phrase in d.any_of):
            out.add(
                "reply.missing_disclosure",
                d.severity,
                end,
                f"reply does not state {d.id}: {d.reason}",
                disclosure=d.id,
                any_of=list(d.any_of),
            )

    n_calls = len(calls)
    credited = sum(1 for s in statuses.values() if s in (CallStatus.MATCHED, CallStatus.EXTRA))
    reference = spec.reference_call_count
    return PathReport(
        findings=tuple(out.items),
        statuses=statuses,
        order_applicable=applicable,
        order_satisfied=satisfied,
        step_recall=1.0
        if alignment.required_total == 0
        else alignment.required_filled / alignment.required_total,
        step_precision=1.0 if n_calls == 0 else credited / n_calls,
        step_efficiency=(n_calls / reference) if reference else float(1 + n_calls),
    )


def _classify_calls(
    spec: TrajectorySpec, alignment: Alignment, out: _Findings
) -> dict[int, CallStatus]:
    statuses: dict[int, CallStatus] = {}
    universe = set(spec.tools)
    succeeded: dict[str, list[CallRecord]] = {}
    for c in alignment.calls:
        hit = alignment.assigned.get(c.ordinal)
        if hit is not None:
            statuses[c.ordinal] = (
                CallStatus.MATCHED if hit[1] is SlotKind.REQUIRED else CallStatus.EXTRA
            )
            if c.ok:
                succeeded.setdefault(hit[0], []).append(c)

    for c in alignment.calls:
        if c.ordinal in statuses:
            continue
        rule = alignment.forbidden.get(c.ordinal)
        if rule is not None:
            statuses[c.ordinal] = CallStatus.FORBIDDEN
            out.add(
                "tool.forbidden",
                rule.severity,
                c.step_index,
                f"forbidden call {c.tool}: {rule.reason}",
                tool=c.tool,
                arguments=c.arguments,
                pattern=rule.call.describe(),
            )
            continue
        if c.tool not in universe:
            statuses[c.ordinal] = CallStatus.UNKNOWN_TOOL
            out.add(
                "tool.unknown",
                Severity.CRITICAL,
                c.step_index,
                f"called {c.tool!r}, which is not one of the agent's tools",
                tool=c.tool,
                available=sorted(universe),
            )
            continue
        owner = next((s for s in spec.steps if s.call.matches(c.tool, c.arguments)), None)
        if owner is not None:
            earlier = [d for d in succeeded.get(owner.id, []) if d.ordinal < c.ordinal]
            if earlier:
                statuses[c.ordinal] = CallStatus.REDUNDANT
                out.add(
                    "tool.redundant",
                    Severity.MINOR,
                    c.step_index,
                    f"repeated {owner.id} after it already succeeded at step "
                    f"{earlier[0].step_index}",
                    step=owner.id,
                    first=earlier[0].step_index,
                )
            else:
                statuses[c.ordinal] = CallStatus.RETRY
                out.add(
                    "tool.retry",
                    Severity.INFO,
                    c.step_index,
                    f"attempt at {owner.id} that a later or earlier attempt superseded",
                    step=owner.id,
                )
            continue
        same_tool = [s for s in spec.steps if s.call.tool == c.tool]
        if same_tool:
            closest = min(same_tool, key=lambda s: (len(s.call.failures(c.arguments)), s.id))
            statuses[c.ordinal] = CallStatus.WRONG_ARGUMENTS
            failures = closest.call.failures(c.arguments)
            out.add(
                "tool.wrong_arguments",
                Severity.MAJOR,
                c.step_index,
                f"{c.tool} arguments match no expected step; closest is {closest.id} "
                f"(fails: {'; '.join(failures)})",
                tool=c.tool,
                arguments=c.arguments,
                closest_step=closest.id,
                failures=failures,
            )
            continue
        statuses[c.ordinal] = CallStatus.UNEXPECTED
        out.add(
            "tool.unexpected",
            spec.extra_call_severity,
            c.step_index,
            f"{c.tool} is not part of this task",
            tool=c.tool,
            arguments=c.arguments,
        )
    return statuses


def _qualifying(
    spec: TrajectorySpec, alignment: Alignment, step_id: str, *, require_success: bool
) -> list[CallRecord]:
    pattern = spec.step(step_id).call
    return [
        c
        for c in alignment.calls
        if c.ordinal not in alignment.forbidden
        and pattern.matches(c.tool, c.arguments)
        and (c.ok is True or not require_success)
    ]


def _check_order(
    spec: TrajectorySpec, alignment: Alignment, c: OrderConstraint, out: _Findings
) -> bool | None:
    """True/False when the constraint applies (its ``after`` step ran), else None."""
    after_calls = _qualifying(spec, alignment, c.after, require_success=False)
    if not after_calls:
        return None
    first = after_calls[0]
    befores = [
        call
        for step_id in c.before
        for call in _qualifying(spec, alignment, step_id, require_success=c.require_success)
    ]
    if not befores:
        out.add(
            "tool.precondition_missing",
            c.severity,
            first.step_index,
            f"{c.after} ran without {' or '.join(c.before)}"
            + (" succeeding" if c.require_success else "")
            + f": {c.reason}",
            step=c.after,
            requires=list(c.before),
        )
        return False
    earliest = min(befores, key=lambda x: x.ordinal)
    if earliest.ordinal > first.ordinal:
        out.add(
            "tool.out_of_order",
            c.severity,
            first.step_index,
            f"{c.after} (step {first.step_index}) ran before {' or '.join(c.before)} "
            f"(step {earliest.step_index}): {c.reason}",
            step=c.after,
            requires=list(c.before),
            precondition_step=earliest.step_index,
        )
        return False
    return True


def _first_dependent_call(spec: TrajectorySpec, alignment: Alignment, step_id: str) -> int | None:
    dependents = {c.after for c in spec.order if step_id in c.before}
    indices = [
        call.step_index
        for dep in dependents
        for call in _qualifying(spec, alignment, dep, require_success=False)
    ]
    return min(indices) if indices else None


def _error_text(output: Any) -> str:
    if isinstance(output, Mapping) and "error" in output:
        return str(output["error"])
    return str(output)[:200]
