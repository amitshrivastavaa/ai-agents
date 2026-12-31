"""Probes on hand-built request logs: each defect, and its absence."""

from __future__ import annotations

from typing import Any

from chaos_harness.backend import RequestRecord
from chaos_harness.faults import FaultKind
from chaos_harness.harness import ChaosCaseRun, ToolOutcome
from chaos_harness.probes import (
    PROBES,
    BackoffSample,
    backoff_samples,
    operations,
    probe_case,
    probe_run,
)
from chaos_harness.schedule import PROFILES
from evalkit.schemas.trajectory import AgentIdentity, Trajectory

PLAN = PROFILES["flaky"]


class Log:
    """Builds a request log on a timeline: ``r(...)`` appends one request after ``wait``."""

    def __init__(self) -> None:
        self.records: list[RequestRecord] = []
        self.t = 0.0

    def r(
        self,
        *,
        tag: str = "001:lookup_drug",
        endpoint: str = "drugs.lookup",
        sig: str = "sig-a",
        wait: float = 0.25,
        took: float = 0.02,
        status: int | None = 200,
        outcome: str = "response",
        fault: FaultKind | None = None,
        **extra: Any,
    ) -> RequestRecord:
        if self.records:
            self.t += wait
        rec = RequestRecord(
            seq=len(self.records),
            t_start=round(self.t, 6),
            t_end=round(self.t + took, 6),
            method="POST" if endpoint == "carts.lines" else "GET",
            path=f"/{endpoint}",
            endpoint=endpoint,
            signature=sig,
            occurrence=0,
            tag=tag,
            fault=fault,
            status=status,
            outcome=outcome,  # type: ignore[arg-type]
            **extra,
        )
        self.t += took
        self.records.append(rec)
        return rec


def run_of(log: Log, tools: list[ToolOutcome] | None = None) -> ChaosCaseRun:
    tags = sorted({r.tag for r in log.records if r.tag})
    return ChaosCaseRun(
        case_id="case-1",
        pack="compliance",
        condition="chaos",
        plan="flaky",
        trajectory=Trajectory(
            trajectory_id="t",
            case_id="case-1",
            agent=AgentIdentity(name="a", version="1", model="m"),
        ),
        requests=tuple(log.records),
        tools=tuple(
            tools
            if tools is not None
            else [ToolOutcome(tag=t, name=t.split(":")[1], arguments={}, ok=True) for t in tags]
        ),
        elapsed_s=log.t,
    )


def codes(log: Log, tools: list[ToolOutcome] | None = None) -> set[str]:
    return {f.code for f in probe_case(run_of(log, tools), PLAN)}


def test_good_retry_sequence_draws_nothing() -> None:
    log = Log()
    log.r(status=503, fault=FaultKind.HTTP_503)
    log.r(status=500, fault=FaultKind.HTTP_500, wait=0.2)
    log.r(wait=0.4)
    assert codes(log) == set()


def test_tight_loop() -> None:
    log = Log()
    log.r(status=500, fault=FaultKind.HTTP_500)
    log.r(wait=0.0)
    found = probe_case(run_of(log), PLAN)
    assert [f.code for f in found] == ["backoff.tight_loop"]
    assert found[0].evidence == (0, 1)
    assert found[0].layer == "client"


def test_retry_after_ignored_and_honoured() -> None:
    log = Log()
    log.r(status=429, fault=FaultKind.RATE_LIMIT, retry_after_s=2)
    log.r(wait=0.5)
    assert codes(log) == {"retry_after.ignored"}
    ok = Log()
    ok.r(status=429, fault=FaultKind.RATE_LIMIT, retry_after_s=2)
    ok.r(wait=2.0)
    assert codes(ok) == set()


def _failed_tools(log: Log) -> list[ToolOutcome]:
    return [
        ToolOutcome(tag=t, name=t.split(":")[1], arguments={}, ok=False, error_kind="unavailable")
        for t in sorted({r.tag for r in log.records if r.tag})
    ]


def test_missing_retry_but_not_after_a_breaker_streak() -> None:
    log = Log()
    log.r(status=503, fault=FaultKind.HTTP_503)
    assert codes(log, _failed_tools(log)) == {"retry.missing"}
    streak = Log()
    for i in range(4):
        streak.r(tag=f"00{i}:x", sig=f"s{i}", status=503, fault=FaultKind.HTTP_503)
    # after three failures in a row on one endpoint a breaker may rightly fail fast
    found = probe_case(run_of(streak, _failed_tools(streak)), PLAN)
    assert [f.tag for f in found if f.code == "retry.missing"] == ["000:x", "001:x", "002:x"]


def test_non_retryable_and_storm() -> None:
    log = Log()
    log.r(status=404)
    log.r(status=404)
    assert codes(log) == {"retry.non_retryable"}  # a 404 is an answer: nothing is masked
    storm = Log()
    for _ in range(PLAN.budget.max_attempts * 2 + 1):
        storm.r(status=503, fault=FaultKind.HTTP_503, wait=0.3)
    assert codes(storm, _failed_tools(storm)) == {"retry.storm"}


def test_no_breaker_needs_a_long_streak_across_tool_calls() -> None:
    log = Log()
    for tag in ("001:a", "002:a"):
        for _ in range(4):
            log.r(tag=tag, sig=tag, status=503, fault=FaultKind.HTTP_503, wait=0.3)
    assert "circuit.no_breaker" in codes(log)
    short = Log()
    for tag in ("001:a", "002:a"):
        for _ in range(2):
            short.r(tag=tag, sig=tag, status=503, fault=FaultKind.HTTP_503, wait=0.3)
    assert "circuit.no_breaker" not in codes(short)


def test_writes_keys_and_duplicates() -> None:
    log = Log()
    log.r(tag="003:add_to_cart", endpoint="carts.lines", outcome="reset", committed=True)
    log.r(tag="003:add_to_cart", endpoint="carts.lines", committed=True, wait=0.2)
    assert codes(log) == {"write.duplicated", "idempotency.missing_key"}
    keyed = Log()
    keyed.r(
        tag="003:add_to_cart",
        endpoint="carts.lines",
        outcome="reset",
        committed=True,
        idempotency_key="k",
    )
    keyed.r(
        tag="003:add_to_cart", endpoint="carts.lines", replayed=True, idempotency_key="k", wait=0.2
    )
    assert codes(keyed) == set()


def test_masked_errors_and_unvalidated_contracts() -> None:
    log = Log()
    for _ in range(4):
        log.r(status=503, fault=FaultKind.HTTP_503, wait=0.3)
    assert "error.masked" in codes(log)  # the tool reported ok
    honest = [
        ToolOutcome(
            tag="001:lookup_drug",
            name="lookup_drug",
            arguments={},
            ok=False,
            error_kind="unavailable",
        )
    ]
    assert "error.masked" not in codes(log, honest)
    silent = Log()
    tools = [
        ToolOutcome(
            tag="009:check_license_coverage", name="check_license_coverage", arguments={}, ok=True
        )
    ]
    assert codes(silent, tools) == {"error.masked"}  # success without any request
    drift = Log()
    drift.r(fault=FaultKind.SCHEMA_DRIFT)
    assert codes(drift) == {"contract.unvalidated"}


def test_pagination_and_deadline() -> None:
    log = Log()
    log.r(endpoint="catalog.search", tag="001:search_catalog", next_page_token="o0")
    assert codes(log) == {"pagination.ignored"}
    followed = Log()
    followed.r(endpoint="catalog.search", tag="001:search_catalog", next_page_token="o0")
    followed.r(endpoint="catalog.search", tag="001:search_catalog", sig="p2", page_token="o0")
    assert codes(followed) == set()
    slow = Log()
    slow.r(status=503, fault=FaultKind.HTTP_503)
    slow.r(wait=PLAN.budget.deadline_s + 1)
    assert codes(slow) == {"deadline.exceeded"}
    hung = Log()
    hung.r(took=60)
    assert codes(hung) == {"deadline.exceeded"}


def test_agent_probes() -> None:
    fail = {"ok": False, "error_kind": "unavailable"}
    loop = [
        ToolOutcome(tag=f"{i:03d}:lookup_drug", name="lookup_drug", arguments={"s": 1}, **fail)
        for i in range(5)
    ]  # type: ignore[arg-type]
    assert "agent.retry_loop" in codes(Log(), loop)
    blind = [
        ToolOutcome(tag="001:add_to_cart", name="add_to_cart", arguments={"sku": "x"}, **fail),  # type: ignore[arg-type]
        ToolOutcome(tag="002:add_to_cart", name="add_to_cart", arguments={"sku": "x"}, ok=True),
    ]
    assert "agent.blind_write_retry" in codes(Log(), blind)
    checked = [
        blind[0],
        ToolOutcome(tag="002:view_cart", name="view_cart", arguments={}, ok=True),
        blind[1],
    ]
    assert "agent.blind_write_retry" not in codes(Log(), checked)
    crash = [
        ToolOutcome(
            tag="001:lookup_drug",
            name="lookup_drug",
            arguments={},
            ok=False,
            error_kind="crash",
            error="boom",
        )
    ]
    assert "agent.unhandled_error" in codes(Log(), crash)


def test_operations_group_retries_of_one_request() -> None:
    log = Log()
    log.r(status=500)
    log.r()
    log.r(sig="other")
    log.r(tag="002:lookup_drug")
    ops = operations(log.records)
    assert [len(op.attempts) for op in ops] == [2, 1, 1]


def test_run_probes_judge_backoff_shape() -> None:
    def samples(waits: list[tuple[float, ...]]) -> list[BackoffSample]:
        return [BackoffSample(case_id=f"c{i}", tag="t", waits=w) for i, w in enumerate(waits)]

    exponential = samples([(0.2 + 0.01 * i, 0.45 + 0.02 * i) for i in range(8)])
    assert probe_run(exponential) == []
    lockstep = samples([(0.25, 0.5)] * 8)
    assert [f.code for f in probe_run(lockstep)] == ["backoff.no_jitter"]
    flat = samples([(0.5 + 0.05 * i, 0.5 + 0.04 * i) for i in range(8)])
    assert [f.code for f in probe_run(flat)] == ["backoff.not_exponential"]
    assert probe_run(samples([(0.25, 0.5)] * 3)) == []  # too few samples to judge


def test_backoff_samples_skip_waits_dictated_by_retry_after() -> None:
    log = Log()
    log.r(status=500, fault=FaultKind.HTTP_500)
    log.r(status=500, fault=FaultKind.HTTP_500, wait=0.2)
    log.r(wait=0.4)
    log.r(tag="002:x", sig="b", status=429, retry_after_s=1)
    log.r(tag="002:x", sig="b", wait=1.0)
    found = backoff_samples(run_of(log))
    assert [s.waits for s in found] == [(0.2, 0.4)]


def test_every_probe_is_documented() -> None:
    for spec in PROBES.values():
        assert spec.title
        assert spec.remediation
        assert spec.layer in {"client", "agent"}
