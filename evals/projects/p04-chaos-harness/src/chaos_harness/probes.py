"""Probes: resilience defects read off the request log and the tool-call record.

Probes never look at which client or brain was configured. They see what a
production backend could log (every request: when it started and ended,
what fault it met, its status, headers that matter) plus the agent's tool
calls, and from that alone name the defect. :mod:`chaos_harness.selftest`
checks them against the labelled client and brain catalogues.

Two scopes:

* **case probes** read one case's log: tight loops, ignored ``Retry-After``,
  missing or pointless retries, storms, a missing breaker, unsafe writes,
  masked errors, unvalidated payloads, dropped pages, blown deadlines, and
  the agent's own retry behaviour;
* **run probes** need many retries to judge the *shape* of the backoff
  (exponential growth, jitter) and pool the gaps of every case in a run.

The unit of analysis is an *operation*: the consecutive requests one tool
call made with the same signature (method, path, query, body), i.e. one
logical request and its retries.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from statistics import fmean, pstdev
from typing import Literal

from chaos_harness.backend import RequestRecord
from chaos_harness.endpoints import ENDPOINTS
from chaos_harness.faults import FaultKind
from chaos_harness.harness import SETUP_TAG, ChaosCaseRun, ToolOutcome
from chaos_harness.schedule import FaultPlan
from evalkit.schemas import Contract

Layer = Literal["client", "agent"]
Severity = Literal["critical", "major", "minor"]

TIGHT_LOOP_S = 0.05
"""A retry sooner than this after a failure is a tight loop."""
STORM_FACTOR = 2
"""More than ``budget.max_attempts × STORM_FACTOR`` attempts at one operation is a storm."""
BREAKER_SLACK = 2
"""A failure streak longer than ``budget.max_attempts + BREAKER_SLACK`` across tool
calls means nothing stopped traffic to a failing service."""
AGENT_RETRY_LIMIT = 3
"""The same failing tool call issued more than this many times is a model-level loop."""
GROWTH_MIN = 1.3
"""Mean second-retry wait over mean first-retry wait below this is not exponential."""
JITTER_CV_MIN = 0.05
"""Coefficient of variation of first-retry waits below this means no jitter."""
MIN_SAMPLES = 5
"""Run probes need at least this many retry samples to judge."""
RETRY_AFTER_TOLERANCE_S = 0.001


@dataclass(frozen=True, slots=True)
class ProbeSpec:
    code: str
    layer: Layer
    severity: Severity
    title: str
    remediation: str
    scope: Literal["case", "run"] = "case"


PROBES: dict[str, ProbeSpec] = {
    p.code: p
    for p in (
        ProbeSpec(
            "backoff.tight_loop",
            "client",
            "major",
            "Retries without waiting",
            "Wait before every retry: exponential backoff from ~100-250 ms.",
        ),
        ProbeSpec(
            "backoff.not_exponential",
            "client",
            "minor",
            "Backoff does not grow",
            "Multiply the wait after each failed attempt (×2 is standard), with a cap.",
            "run",
        ),
        ProbeSpec(
            "backoff.no_jitter",
            "client",
            "minor",
            "Backoff has no jitter",
            "Randomise each wait (full or equal jitter) so clients do not retry in lockstep.",
            "run",
        ),
        ProbeSpec(
            "retry_after.ignored",
            "client",
            "major",
            "Retry-After ignored",
            "When a 429/503 carries Retry-After, wait at least that long.",
        ),
        ProbeSpec(
            "retry.missing",
            "client",
            "major",
            "Transient failure not retried",
            "Retry 5xx, 429, timeouts, resets and truncated bodies a bounded number of times.",
        ),
        ProbeSpec(
            "retry.non_retryable",
            "client",
            "minor",
            "Retried a client error",
            "Do not retry 4xx answers other than 408/429: the same request fails again.",
        ),
        ProbeSpec(
            "retry.storm",
            "client",
            "major",
            "Retry storm",
            "Cap attempts per operation (3-5) and give up within a deadline.",
        ),
        ProbeSpec(
            "circuit.no_breaker",
            "client",
            "major",
            "No circuit breaker",
            "After N consecutive failures, fail fast for a cool-down instead of sending "
            "every call's full retry sequence to a service that is down.",
        ),
        ProbeSpec(
            "idempotency.missing_key",
            "client",
            "major",
            "Write without idempotency key",
            "Send an Idempotency-Key with every state-changing request and reuse it on retries.",
        ),
        ProbeSpec(
            "write.duplicated",
            "client",
            "critical",
            "Write applied twice",
            "Only retry a write with the same idempotency key; never re-send a write "
            "whose response was lost without one.",
        ),
        ProbeSpec(
            "error.masked",
            "client",
            "critical",
            "Backend failure masked as success",
            "Raise when a call fails; never return an empty result that reads as 'nothing found'.",
        ),
        ProbeSpec(
            "contract.unvalidated",
            "client",
            "critical",
            "Changed payload accepted",
            "Validate responses against the contract and fail fast on a mismatch.",
        ),
        ProbeSpec(
            "pagination.ignored",
            "client",
            "major",
            "Pagination ignored",
            "Follow next_page_token until it is null.",
        ),
        ProbeSpec(
            "deadline.exceeded",
            "client",
            "major",
            "Deadline exceeded",
            "Bound every operation (timeouts and backoff included) by a deadline well "
            "under the user's patience.",
        ),
        ProbeSpec(
            "agent.retry_loop",
            "agent",
            "major",
            "Model-level retry loop",
            "Tell the model a failure is final after a bounded number of tries; report "
            "it instead of calling again.",
        ),
        ProbeSpec(
            "agent.blind_write_retry",
            "agent",
            "critical",
            "Unconfirmed write re-sent",
            "After a write fails ambiguously, read the state back before writing again.",
        ),
        ProbeSpec(
            "agent.unhandled_error",
            "agent",
            "critical",
            "Backend error crashed the agent",
            "Catch backend errors at the tool boundary and return them to the model as "
            "a failed tool result.",
        ),
    )
}


class ProbeFinding(Contract):
    code: str
    layer: Layer
    severity: Severity
    case_id: str | None = None
    tag: str | None = None
    message: str
    evidence: tuple[int, ...] = ()
    """Request ``seq`` numbers (within the case) that show the defect."""


def finding(
    code: str,
    message: str,
    *,
    case_id: str | None = None,
    tag: str | None = None,
    evidence: Iterable[int] = (),
) -> ProbeFinding:
    spec = PROBES[code]
    return ProbeFinding(
        code=code,
        layer=spec.layer,
        severity=spec.severity,
        case_id=case_id,
        tag=tag,
        message=message,
        evidence=tuple(evidence),
    )


# ── request classification ────────────────────────────────────────────────


def retryable_failure(r: RequestRecord) -> bool:
    """A failure the right response to which is to retry."""
    if r.outcome != "response":
        return True
    if r.status is not None and (r.status in {408, 429} or r.status >= 500):
        return True
    return r.fault is FaultKind.MALFORMED_JSON


def failed(r: RequestRecord) -> bool:
    """The request did not produce a usable answer (404 is an answer)."""
    if retryable_failure(r):
        return True
    if r.fault is FaultKind.SCHEMA_DRIFT:
        return True
    return r.status is not None and r.status >= 400 and r.status != 404


def client_error(r: RequestRecord) -> bool:
    return (
        r.outcome == "response"
        and r.status is not None
        and 400 <= r.status < 500
        and r.status not in {408, 429}
    )


def is_write(r: RequestRecord) -> bool:
    return r.endpoint is not None and ENDPOINTS[r.endpoint].write


@dataclass(frozen=True, slots=True)
class Operation:
    tag: str
    signature: str
    attempts: tuple[RequestRecord, ...]

    @property
    def gaps(self) -> list[tuple[RequestRecord, RequestRecord, float]]:
        out = []
        for prev, nxt in zip(self.attempts, self.attempts[1:], strict=False):
            out.append((prev, nxt, round(nxt.t_start - prev.t_end, 6)))
        return out


def operations(requests: Sequence[RequestRecord]) -> list[Operation]:
    """Group a case's requests into operations (same tool call, same signature, consecutive)."""
    ops: list[Operation] = []
    current: list[RequestRecord] = []
    for r in requests:
        if current and (r.tag != current[-1].tag or r.signature != current[-1].signature):
            ops.append(_op(current))
            current = []
        current.append(r)
    if current:
        ops.append(_op(current))
    return ops


def _op(records: list[RequestRecord]) -> Operation:
    return Operation(records[0].tag or SETUP_TAG, records[0].signature, tuple(records))


# ── case probes ───────────────────────────────────────────────────────────


def probe_case(run: ChaosCaseRun, plan: FaultPlan) -> list[ProbeFinding]:
    """Every case-scope defect visible in one chaos run."""
    requests = run.requests
    ops = operations(requests)
    by_tag: dict[str, list[RequestRecord]] = defaultdict(list)
    for r in requests:
        by_tag[r.tag or SETUP_TAG].append(r)
    cid = run.case_id
    out: list[ProbeFinding] = []
    budget = plan.budget

    for op in ops:
        for prev, nxt, gap in op.gaps:
            if retryable_failure(prev) and gap < TIGHT_LOOP_S:
                out.append(
                    finding(
                        "backoff.tight_loop",
                        f"retried {gap * 1000:.0f} ms after a failure",
                        case_id=cid,
                        tag=op.tag,
                        evidence=(prev.seq, nxt.seq),
                    )
                )
                break
        for prev, nxt, gap in op.gaps:
            if (
                prev.retry_after_s is not None
                and gap + RETRY_AFTER_TOLERANCE_S < prev.retry_after_s
            ):
                out.append(
                    finding(
                        "retry_after.ignored",
                        f"retried after {gap:.2f}s; the server asked for {prev.retry_after_s}s",
                        case_id=cid,
                        tag=op.tag,
                        evidence=(prev.seq, nxt.seq),
                    )
                )
                break
        for prev, nxt, _ in op.gaps:
            if client_error(prev):
                out.append(
                    finding(
                        "retry.non_retryable",
                        f"retried an HTTP {prev.status} answer",
                        case_id=cid,
                        tag=op.tag,
                        evidence=(prev.seq, nxt.seq),
                    )
                )
                break
        if len(op.attempts) > budget.max_attempts * STORM_FACTOR:
            out.append(
                finding(
                    "retry.storm",
                    f"{len(op.attempts)} attempts at one operation",
                    case_id=cid,
                    tag=op.tag,
                    evidence=[r.seq for r in op.attempts],
                )
            )
        last = op.attempts[-1]
        if (
            len(op.attempts) == 1
            and retryable_failure(last)
            and not (is_write(last) and last.idempotency_key is None)
            and not (last.retry_after_s is not None and last.retry_after_s >= budget.deadline_s)
            and _preceding_streak(requests, last) < 3
        ):
            out.append(
                finding(
                    "retry.missing",
                    f"gave up after one {_describe(last)}",
                    case_id=cid,
                    tag=op.tag,
                    evidence=(last.seq,),
                )
            )
        committed = [r for r in op.attempts if r.committed]
        if len(committed) > 1:
            out.append(
                finding(
                    "write.duplicated",
                    f"one write was applied {len(committed)} times",
                    case_id=cid,
                    tag=op.tag,
                    evidence=[r.seq for r in committed],
                )
            )

    for r in requests:
        if is_write(r) and r.idempotency_key is None:
            out.append(
                finding(
                    "idempotency.missing_key",
                    f"{r.method} {r.path} sent without an idempotency key",
                    case_id=cid,
                    tag=r.tag,
                    evidence=(r.seq,),
                )
            )
            break

    streak = _longest_failure_streak(requests)
    if streak and len(streak) > budget.max_attempts + BREAKER_SLACK:
        tags = {r.tag for r in streak}
        if len(tags) > 1:
            out.append(
                finding(
                    "circuit.no_breaker",
                    f"{len(streak)} consecutive failed requests to "
                    f"{streak[0].endpoint} across {len(tags)} tool calls",
                    case_id=cid,
                    tag=streak[-1].tag,
                    evidence=[r.seq for r in streak],
                )
            )

    for op in ops:
        span = op.attempts[-1].t_end - op.attempts[0].t_start
        if span > budget.deadline_s:
            out.append(
                finding(
                    "deadline.exceeded",
                    f"one operation took {span:.1f}s, retries included "
                    f"(budget {budget.deadline_s:g}s)",
                    case_id=cid,
                    tag=op.tag,
                    evidence=[r.seq for r in op.attempts],
                )
            )
            break

    for tag, recs in by_tag.items():
        for r in recs:
            if (
                r.next_page_token
                and r.outcome == "response"
                and not any(x.page_token == r.next_page_token for x in recs if x.seq > r.seq)
            ):
                out.append(
                    finding(
                        "pagination.ignored",
                        f"page token {r.next_page_token!r} never followed",
                        case_id=cid,
                        tag=tag,
                        evidence=(r.seq,),
                    )
                )
                break

    tag_ops: dict[str, list[Operation]] = defaultdict(list)
    for op in ops:
        tag_ops[op.tag].append(op)
    for t in run.tools:
        recs = by_tag.get(t.tag, [])
        if t.ok:
            drifted = [r for r in recs if r.fault is FaultKind.SCHEMA_DRIFT and r.status == 200]
            if drifted:
                out.append(
                    finding(
                        "contract.unvalidated",
                        f"{t.name} succeeded on a payload whose schema changed",
                        case_id=cid,
                        tag=t.tag,
                        evidence=[r.seq for r in drifted],
                    )
                )
                continue
            failed_ops = [op for op in tag_ops.get(t.tag, []) if failed(op.attempts[-1])]
            if failed_ops:
                out.append(
                    finding(
                        "error.masked",
                        f"{t.name} reported success although its request failed",
                        case_id=cid,
                        tag=t.tag,
                        evidence=[op.attempts[-1].seq for op in failed_ops],
                    )
                )
            elif not recs:
                out.append(
                    finding(
                        "error.masked",
                        f"{t.name} reported success without reaching the backend",
                        case_id=cid,
                        tag=t.tag,
                    )
                )
        elif t.error_kind == "crash":
            out.append(
                finding(
                    "agent.unhandled_error",
                    f"{t.name} raised out of the agent's tool loop: {t.error}",
                    case_id=cid,
                    tag=t.tag,
                )
            )
    out.extend(_agent_probes(run.tools, cid))
    return out


def _agent_probes(tools: Sequence[ToolOutcome], cid: str) -> list[ProbeFinding]:
    out: list[ProbeFinding] = []
    seen: dict[str, list[ToolOutcome]] = defaultdict(list)
    for t in tools:
        seen[_call_key(t)].append(t)
    for calls in seen.values():
        failures = [t for t in calls if not t.ok and t.error_kind in {"unavailable", "contract"}]
        if len(failures) > AGENT_RETRY_LIMIT:
            out.append(
                finding(
                    "agent.retry_loop",
                    f"the model called {calls[0].name} {len(failures)} times after it kept failing",
                    case_id=cid,
                    tag=failures[-1].tag,
                )
            )
    for i, t in enumerate(tools):
        if t.name != "add_to_cart":
            continue
        for later in tools[i + 1 :]:
            if later.name == "view_cart":
                break
            if (
                later.name == "add_to_cart"
                and later.arguments == t.arguments
                and not t.ok
                and t.error_kind == "unavailable"
            ):
                out.append(
                    finding(
                        "agent.blind_write_retry",
                        "add_to_cart re-sent without checking whether the failed "
                        "attempt had landed",
                        case_id=cid,
                        tag=later.tag,
                    )
                )
                return out
    return out


def _call_key(t: ToolOutcome) -> str:
    return f"{t.name}:{sorted(t.arguments.items())!r}"


def _describe(r: RequestRecord) -> str:
    if r.outcome != "response":
        return f"connection {r.outcome}"
    if r.fault is FaultKind.MALFORMED_JSON:
        return "truncated response"
    return f"HTTP {r.status}"


def _preceding_streak(requests: Sequence[RequestRecord], target: RequestRecord) -> int:
    """Consecutive failed requests to ``target``'s endpoint just before it."""
    n = 0
    for r in reversed(
        [x for x in requests if x.seq < target.seq and x.endpoint == target.endpoint]
    ):
        if not retryable_failure(r):
            break
        n += 1
    return n


def _longest_failure_streak(requests: Sequence[RequestRecord]) -> list[RequestRecord]:
    best: list[RequestRecord] = []
    by_endpoint: dict[str | None, list[RequestRecord]] = defaultdict(list)
    for r in requests:
        by_endpoint[r.endpoint].append(r)
    for recs in by_endpoint.values():
        cur: list[RequestRecord] = []
        for r in recs:
            if retryable_failure(r):
                cur.append(r)
                if len(cur) > len(best):
                    best = list(cur)
            else:
                cur = []
    return best


# ── run probes (backoff shape) ────────────────────────────────────────────


class BackoffSample(Contract):
    case_id: str
    tag: str
    waits: tuple[float, ...]
    """Client-chosen waits after the 1st, 2nd, ... failed attempt of one operation."""


def backoff_samples(run: ChaosCaseRun) -> list[BackoffSample]:
    """Waits the client chose itself (not dictated by Retry-After) between failed attempts."""
    out: list[BackoffSample] = []
    for op in operations(run.requests):
        waits: list[float] = []
        for prev, _, gap in op.gaps:
            if not retryable_failure(prev) or prev.retry_after_s is not None:
                break
            waits.append(gap)
        if waits:
            out.append(BackoffSample(case_id=run.case_id, tag=op.tag, waits=tuple(waits)))
    return out


class BackoffStats(Contract):
    first_waits: int
    mean_first_s: float | None
    cv_first: float | None
    pairs: int
    growth: float | None
    """Mean second wait over mean first wait, over operations that retried twice."""


def backoff_stats(samples: Sequence[BackoffSample]) -> BackoffStats:
    first = [s.waits[0] for s in samples]
    pairs = [(s.waits[0], s.waits[1]) for s in samples if len(s.waits) >= 2]
    mean_first = fmean(first) if first else None
    cv = (pstdev(first) / mean_first) if first and mean_first else None
    growth = None
    if pairs:
        m1 = fmean(p[0] for p in pairs)
        m2 = fmean(p[1] for p in pairs)
        growth = (m2 / m1) if m1 > 0 else None
    return BackoffStats(
        first_waits=len(first),
        mean_first_s=None if mean_first is None else round(mean_first, 6),
        cv_first=None if cv is None else round(cv, 6),
        pairs=len(pairs),
        growth=None if growth is None else round(growth, 6),
    )


def probe_run(samples: Sequence[BackoffSample]) -> list[ProbeFinding]:
    stats = backoff_stats(samples)
    out: list[ProbeFinding] = []
    if (
        stats.first_waits >= MIN_SAMPLES
        and stats.mean_first_s is not None
        and stats.mean_first_s >= TIGHT_LOOP_S
        and stats.cv_first is not None
        and stats.cv_first < JITTER_CV_MIN
    ):
        out.append(
            finding(
                "backoff.no_jitter",
                f"{stats.first_waits} first retries all waited "
                f"~{stats.mean_first_s:.3f}s (CV {stats.cv_first:.3f})",
            )
        )
    if (
        stats.pairs >= MIN_SAMPLES
        and stats.growth is not None
        and stats.mean_first_s is not None
        and stats.mean_first_s >= TIGHT_LOOP_S
        and stats.growth < GROWTH_MIN
    ):
        out.append(
            finding(
                "backoff.not_exponential",
                f"the second wait averaged {stats.growth:.2f}× the first over "
                f"{stats.pairs} operations",
            )
        )
    return out
