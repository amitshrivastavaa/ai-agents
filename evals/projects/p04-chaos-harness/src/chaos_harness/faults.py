"""The fault catalogue: what a hostile backend can do to a request.

Every fault is something production HTTP backends really do. Each entry says
whether retrying is the right response (``transient``) and which requests it
can hit, so schedules only inject faults that make sense for a request and
the probes know what a well-behaved client should have done.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal


class FaultKind(StrEnum):
    HTTP_500 = "http_500"
    HTTP_502 = "http_502"
    HTTP_503 = "http_503"
    RATE_LIMIT = "http_429"
    TIMEOUT = "timeout"
    SLOW = "slow"
    CONNECTION_RESET = "connection_reset"
    RESET_AFTER_COMMIT = "reset_after_commit"
    MALFORMED_JSON = "malformed_json"
    SCHEMA_DRIFT = "schema_drift"
    PARTIAL_PAGE = "partial_page"


Applies = Literal["any", "write", "paged"]


@dataclass(frozen=True, slots=True)
class FaultSpec:
    kind: FaultKind
    title: str
    description: str
    transient: bool
    """Retrying (with backoff) is the correct response."""
    status: int | None
    """HTTP status sent, if the fault produces a response at all."""
    applies: Applies = "any"
    """``write``: only state-changing requests; ``paged``: only paginated listings."""
    expected_client_behaviour: str = ""


FAULTS: dict[FaultKind, FaultSpec] = {
    f.kind: f
    for f in (
        FaultSpec(
            FaultKind.HTTP_500,
            "500 Internal Server Error",
            "The backend failed while handling the request; nothing was changed.",
            transient=True,
            status=500,
            expected_client_behaviour="retry with exponential backoff and jitter",
        ),
        FaultSpec(
            FaultKind.HTTP_502,
            "502 Bad Gateway",
            "A proxy in front of the backend could not reach it.",
            transient=True,
            status=502,
            expected_client_behaviour="retry with exponential backoff and jitter",
        ),
        FaultSpec(
            FaultKind.HTTP_503,
            "503 Service Unavailable",
            "The backend is overloaded or down; may carry Retry-After.",
            transient=True,
            status=503,
            expected_client_behaviour="retry no sooner than Retry-After; stop after a budget",
        ),
        FaultSpec(
            FaultKind.RATE_LIMIT,
            "429 Too Many Requests",
            "The caller exceeded its rate limit; Retry-After says when to come back.",
            transient=True,
            status=429,
            expected_client_behaviour="wait at least Retry-After before the next attempt",
        ),
        FaultSpec(
            FaultKind.TIMEOUT,
            "Read timeout",
            "The backend accepts the request but never answers within the client's timeout. "
            "A write is still applied.",
            transient=True,
            status=None,
            expected_client_behaviour="time out, then retry; writes need an idempotency key",
        ),
        FaultSpec(
            FaultKind.SLOW,
            "Slow response",
            "The response arrives after 2.5 s, within a sane client timeout.",
            transient=True,
            status=200,
            expected_client_behaviour="wait for it; do not retry while a request is in flight",
        ),
        FaultSpec(
            FaultKind.CONNECTION_RESET,
            "Connection reset",
            "The connection drops before the backend sees the request.",
            transient=True,
            status=None,
            expected_client_behaviour="retry with backoff",
        ),
        FaultSpec(
            FaultKind.RESET_AFTER_COMMIT,
            "Reset after commit",
            "The backend applies the write, then the connection drops before the response.",
            transient=True,
            status=None,
            applies="write",
            expected_client_behaviour="retry with the same idempotency key so the write "
            "is not applied twice",
        ),
        FaultSpec(
            FaultKind.MALFORMED_JSON,
            "Malformed JSON",
            "200 OK with a truncated, unparseable body.",
            transient=True,
            status=200,
            expected_client_behaviour="treat as a failed attempt and retry",
        ),
        FaultSpec(
            FaultKind.SCHEMA_DRIFT,
            "Schema drift",
            "200 OK with valid JSON whose shape changed (a field was renamed).",
            transient=False,
            status=200,
            expected_client_behaviour="validate the payload, fail fast, do not retry, "
            "never pass a misread value on",
        ),
        FaultSpec(
            FaultKind.PARTIAL_PAGE,
            "Short pages",
            "A listing starts with an empty page and then returns one item per page, each "
            "with a continuation token (as filtered scans do).",
            transient=False,
            status=200,
            applies="paged",
            expected_client_behaviour="follow next_page_token until it is null",
        ),
    )
}

SLOW_LATENCY_S = 2.5
HANG_LATENCY_S = 60.0
"""How long a ``timeout`` fault keeps the request open (longer than any sane timeout)."""
BASE_LATENCY_S = 0.02
"""Latency of a healthy response."""
