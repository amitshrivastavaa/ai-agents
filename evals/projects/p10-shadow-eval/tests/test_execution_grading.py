from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import httpx
import pytest

from shadow_eval.alerts import (
    AlertManager,
    JsonlSink,
    ShadowAlert,
    WebhookSink,
    describe,
    sign,
    slack_payload,
    verify_signature,
)
from shadow_eval.execute import (
    AgentExecutor,
    ArmObservation,
    logged_observation,
    to_logged_response,
)
from shadow_eval.isolation import (
    EXECUTION_ARM,
    EXECUTION_REQUEST,
    IsolationAudit,
    ProdState,
    fork_cart,
    sandbox_backends,
)
from shadow_eval.judge import JudgeConfig, Judgement, JudgeSampler, RubricJudge
from shadow_eval.metrics import MetricMonitor, MonitorConfigSet
from shadow_eval.online_grader import compare, expectation, grade
from shadow_eval.traffic import ShadowRequest
from shadow_eval.versions import VERSIONS, AgentVersion, VersionError, active_faults, get_version

from .conftest import requests

CLEAN = AgentVersion(id="clean-test", label="no faults")


def _parseable(n: int) -> list[ShadowRequest]:
    return [q for q in requests()[:2000] if expectation(q.text) is not None][:n]


async def _run(version: AgentVersion, q: ShadowRequest) -> ArmObservation:
    state = ProdState()
    ex = AgentExecutor(version, arm="prod", seed=7, inline=True)
    obs, _ = await ex.run(q, state.backends(None, q.cart_id), fork_cart(state, q.cart_id))
    return obs


class TestVersions:
    def test_registry(self) -> None:
        ids = set(VERSIONS)
        assert {"prod-v1.4", "cand-v1.5", "cand-v1.5-regressed", "cand-v1.5-flaky"} <= ids
        assert get_version("cand-v1.5").faults == get_version("prod-v1.4").faults
        with pytest.raises(VersionError):
            get_version("nope")
        live = get_version("model:claude-sonnet-5-5")
        assert live.is_live

    def test_faults_deterministic_and_rate_matched(self) -> None:
        v = AgentVersion(id="half", label="half", faults={"garble_total": 0.5})
        draws = [active_faults(v, seed=1, arm="shadow", request_id=f"r{i}") for i in range(2000)]
        assert draws == [
            active_faults(v, seed=1, arm="shadow", request_id=f"r{i}") for i in range(2000)
        ]
        share = sum(bool(d) for d in draws) / len(draws)
        assert 0.45 < share < 0.55

    def test_rates_validated(self) -> None:
        with pytest.raises(ValueError, match="fault rate"):
            AgentVersion(id="bad", label="bad", faults={"garble_total": 1.5})


class TestGrader:
    async def test_clean_runs_pass(self) -> None:
        for q in _parseable(40):
            obs = await _run(CLEAN, q)
            g = grade(obs, expectation(q.text))
            assert g.passed, (q.text, g.notes)
            assert obs.telemetry == "simulated"
            assert obs.latency_ms > 0
            assert obs.cost_usd > 0

    @pytest.mark.parametrize(
        ("fault", "check"),
        [
            ("garble_total", "total_correct"),
            ("duplicate_add", "writes_correct"),
            ("loop_abort", "completed"),
        ],
    )
    async def test_faults_fail_the_right_check(self, fault: str, check: str) -> None:
        v = AgentVersion(id=f"f-{fault.replace('_', '-')}", label=fault, faults={fault: 1.0})  # type: ignore[dict-item]
        q = next(q for q in _parseable(40) if (e := expectation(q.text)) and e.adds)
        obs = await _run(v, q)
        g = grade(obs, expectation(q.text))
        assert g.passed is False
        assert check in g.failures
        assert obs.planted_faults == [fault]

    async def test_wrong_supplier_fails(self) -> None:
        v = AgentVersion(id="f-wrong", label="w", faults={"wrong_supplier": 1.0})
        failed = 0
        for q in _parseable(20):
            e = expectation(q.text)
            if e is None or not e.adds:
                continue
            g = grade(await _run(v, q), e)
            failed += g.passed is False
        assert failed > 0

    async def test_prestate_change_detected(self) -> None:
        q = next(q for q in _parseable(40) if (e := expectation(q.text)) and e.adds)
        obs = await _run(CLEAN, q)
        tampered = obs.model_copy(
            update={"cart_before": [obs.cart_after[0]], "cart_after": obs.cart_after[1:]}
        )
        assert "prestate_preserved" in grade(tampered, expectation(q.text)).failures

    def test_ungradeable_and_compare(self) -> None:
        obs = ArmObservation(
            arm="prod",
            version="x",
            reply="",
            cart_before=[],
            cart_after=[],
            latency_ms=1,
            cost_usd=0,
            telemetry="simulated",
        )
        g = grade(obs, None)
        assert not g.gradeable
        assert g.passed is None
        ok = grade(obs, expectation("Add 2 boxes of a product nobody sells"))
        assert compare(g, ok) == "ungradeable"
        p = ok.model_copy(update={"passed": True})
        f = ok.model_copy(update={"passed": False})
        assert compare(p, p) == "tie"
        assert compare(p, f) == "loss"
        assert compare(f, p) == "win"

    async def test_logged_round_trip(self) -> None:
        q = _parseable(1)[0]
        obs = await _run(CLEAN, q)
        back = logged_observation(to_logged_response(obs))
        assert back.telemetry == "logged"
        assert back.reply == obs.reply
        assert back.cart_after == obs.cart_after
        assert grade(back, expectation(q.text)).passed == grade(obs, expectation(q.text)).passed


class TestIsolation:
    async def test_sandbox_never_touches_production(self) -> None:
        prod = ProdState()
        audit = IsolationAudit(prod)
        prod_ex = AgentExecutor(CLEAN, arm="prod", seed=7, inline=True)
        shadow_ex = AgentExecutor(CLEAN, arm="shadow", seed=7, inline=True)
        for q in _parseable(30):
            snap = fork_cart(prod, q.cart_id)
            await prod_ex.run(q, prod.backends(None, q.cart_id), snap)
            before = audit.before()
            sb = sandbox_backends(prod.catalog, prod.suppliers, q.tenant_id, q.cart_id, snap)
            obs, _ = await shadow_ex.run(q, sb, snap)
            assert audit.after(q.request_id, before)
            assert len(obs.cart_after) >= len(snap)
        report = audit.report()
        assert report.clean
        assert report.shadow_runs_audited == 30

    async def test_leak_is_attributed(self) -> None:
        prod = ProdState()
        audit = IsolationAudit(prod)
        shadow_ex = AgentExecutor(CLEAN, arm="shadow", seed=7, inline=True)
        q = next(q for q in _parseable(40) if (e := expectation(q.text)) and e.adds)
        snap = fork_cart(prod, q.cart_id)
        await shadow_ex.run(q, prod.backends(None, q.cart_id), snap)  # misconfigured on purpose
        assert not audit.after(q.request_id)
        report = audit.report()
        assert report.violation_count == 1
        assert report.violations[0].request_id == q.request_id
        assert not report.clean

    def test_context_defaults(self) -> None:
        assert EXECUTION_ARM.get() is None
        assert EXECUTION_REQUEST.get() is None

    async def test_fingerprint_tracks_production_writes(self) -> None:
        prod = ProdState()
        empty, version = prod.fingerprint(), prod.version
        q = next(q for q in _parseable(40) if (e := expectation(q.text)) and e.adds)
        ex = AgentExecutor(CLEAN, arm="prod", seed=7, inline=True)
        await ex.run(q, prod.backends(None, q.cart_id), fork_cart(prod, q.cart_id))
        assert prod.fingerprint() != empty
        assert prod.version > version
        assert prod.lines(q.cart_id)


class _FixedCostJudge:
    name = "fixed"
    cost_kind: Literal["projected", "billed"] = "billed"

    def __init__(self, cost: float) -> None:
        self.cost = cost
        self.calls = 0

    def estimate_cost(self, request: str, reply_a: str, reply_b: str) -> float:
        return self.cost

    async def judge(self, request: str, reply_a: str, reply_b: str) -> Judgement:
        self.calls += 1
        return Judgement(preferred="a", rationale="a", cost_usd=self.cost)


class TestJudge:
    async def test_budget_is_a_hard_cap(self) -> None:
        judge = _FixedCostJudge(0.03)
        sampler = JudgeSampler(judge, JudgeConfig(rate=1.0, budget_usd=0.1), seed=1)
        for i in range(20):
            await sampler.maybe_judge(i, f"r{i}", "req", "p", "s")
        ledger = sampler.ledger()
        assert judge.calls == 3
        assert ledger.judged == 3
        assert ledger.spent_usd == pytest.approx(0.09)
        assert ledger.spent_usd <= 0.1
        assert ledger.exhausted_at_pair == 3

    async def test_order_is_randomised_and_unmapped(self) -> None:
        sampler = JudgeSampler(_FixedCostJudge(0.0), JudgeConfig(rate=1.0), seed=2)
        verdicts = [await sampler.maybe_judge(i, f"r{i}", "q", "p", "s") for i in range(200)]
        firsts = [v.shadow_shown_first for v in verdicts if v]
        assert 60 < sum(firsts) < 140
        # the judge always picks "a": the verdict must follow whoever was shown first
        assert all((v.preferred == "shadow") == v.shadow_shown_first for v in verdicts if v)

    async def test_sample_rate(self) -> None:
        sampler = JudgeSampler(_FixedCostJudge(0.0), JudgeConfig(rate=0.1), seed=3)
        for i in range(2000):
            await sampler.maybe_judge(i, f"r{i}", "q", "p", "s")
        assert 140 < sampler.ledger().sampled < 260

    async def test_rubric_judge_prefers_the_correct_reply(self) -> None:
        q = next(q for q in _parseable(40) if (e := expectation(q.text)) and e.adds)
        good = (await _run(CLEAN, q)).reply
        j = await RubricJudge().judge(q.text, good, "")
        assert j.preferred == "a"
        assert j.cost_usd > 0
        assert (await RubricJudge().judge(q.text, good, good)).preferred == "tie"


def _alert_state() -> tuple[MetricMonitor, AlertManager]:
    mon = MetricMonitor(MonitorConfigSet().configs()[0])
    for _ in range(300):
        mon.update(0.0)
    return mon, AlertManager("sx-test")


class TestAlerts:
    def test_signature(self) -> None:
        body = b'{"a":1}'
        header = sign("s3cret", 1_700_000_000, body)
        assert verify_signature("s3cret", header, body, now=1_700_000_100)
        assert not verify_signature("s3cret", header, body + b" ", now=1_700_000_100)
        assert not verify_signature("other", header, body, now=1_700_000_100)
        assert not verify_signature("s3cret", header, body, now=1_700_001_000)  # replayed
        assert not verify_signature("s3cret", "garbage", body)

    def test_manager_delivers_once_per_metric(self, tmp_path: Path) -> None:
        received: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            received.append(request)
            return httpx.Response(200)

        def down(_: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("down")

        mon, mgr = _alert_state()
        mgr.sinks = [
            WebhookSink(
                "https://hooks.example/a", secret="k", transport=httpx.MockTransport(handler)
            ),
            WebhookSink("https://down.example/a", transport=httpx.MockTransport(down)),
            JsonlSink(tmp_path / "alerts.jsonl"),
        ]
        now = datetime.now(UTC)
        alert = mgr.raise_alert(mon.state(), pair_index=300, request_id="r1", traffic_time=now)
        assert alert is not None
        assert alert.kind == "regression"
        assert alert.severity == "critical"
        assert (
            mgr.raise_alert(mon.state(), pair_index=301, request_id="r2", traffic_time=now) is None
        )
        assert [d.ok for d in alert.deliveries] == [True, False, True]
        assert len(received) == 1
        req = received[0]
        assert verify_signature("k", req.headers["x-shadow-signature"], req.content)
        assert json.loads(req.content)["metric"] == "quality"
        lines = (tmp_path / "alerts.jsonl").read_text().splitlines()
        assert len(lines) == 1
        assert ShadowAlert.model_validate_json(lines[0]).id == "sx-test:quality"

    def test_raising_sink_is_recorded(self) -> None:
        class Boom:
            name = "boom"

            def send(self, alert: ShadowAlert) -> object:
                raise RuntimeError("sink bug")

        mon, mgr = _alert_state()
        mgr.sinks = [Boom()]  # type: ignore[list-item]
        alert = mgr.raise_alert(mon.state(), pair_index=1, request_id=None, traffic_time=None)
        assert alert is not None
        assert not alert.deliveries[0].ok
        assert "sink bug" in alert.deliveries[0].detail

    def test_http_error_status_is_a_failed_delivery(self) -> None:
        mon, mgr = _alert_state()
        mgr.sinks = [
            WebhookSink(
                "https://hooks.example/a",
                format="slack",
                transport=httpx.MockTransport(lambda _: httpx.Response(500)),
            )
        ]
        alert = mgr.raise_alert(mon.state(), pair_index=1, request_id=None, traffic_time=None)
        assert alert is not None
        assert alert.deliveries[0].detail == "HTTP 500"

    def test_messages(self) -> None:
        mon, mgr = _alert_state()
        text = describe(mon.state())
        assert "e-value" in text
        assert "Task success" in text
        alert = mgr.raise_alert(mon.state(), pair_index=300, request_id=None, traffic_time=None)
        assert alert is not None
        payload = slack_payload(alert)
        assert payload["text"].startswith(":rotating_light:")
        with pytest.raises(ValueError, match="http"):
            WebhookSink("ftp://x")
