from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from shadow_eval.cli import main
from shadow_eval.experiment import (
    ExperimentError,
    ExperimentSpec,
    TrafficSpec,
    list_experiments,
    load_example,
    load_experiment,
    load_pairs,
    record_production_log,
    run_experiment,
    save_experiment,
)
from shadow_eval.judge import JudgeConfig
from shadow_eval.pii import pii_values
from shadow_eval.proxy import MessageIn, ProxyConfig, ShadowProxy, create_proxy_app
from shadow_eval.router import RouterConfig
from shadow_eval.traffic import CartLineRecord, RequestLog, ShadowRequest

from .conftest import experiment, log, requests, spec


class TestExperiments:
    def test_aa_is_quiet(self) -> None:
        exp = experiment("cand-v1.5").experiment
        assert exp.status == "completed"
        assert exp.alerts == []
        assert exp.verdict.decision in ("keep_watching", "promote")
        assert exp.isolation.clean
        assert exp.isolation.shadow_runs_audited == exp.pairs
        assert exp.planted is not None
        assert exp.planted.clean_runs_failed == 0
        assert sum(exp.outcomes.values()) == exp.pairs
        assert exp.routing.sticky_violations == 0
        assert exp.arms["prod"].telemetry == "simulated"
        assert exp.judge is not None
        assert exp.judge.judged > 0
        assert exp.judge.spent_usd <= exp.judge.budget_usd

    def test_flaky_candidate_is_blocked(self) -> None:
        exp = experiment("cand-v1.5-flaky").experiment
        metrics = {a.metric for a in exp.alerts}
        assert "errors" in metrics
        assert exp.verdict.decision == "block"
        assert exp.arms["shadow"].error_rate.value > exp.arms["prod"].error_rate.value

    def test_verbose_candidate_breaches_guardrails_only(self) -> None:
        exp = experiment("cand-v1.5-verbose").experiment
        metrics = {a.metric for a in exp.alerts}
        assert {"latency", "cost"} <= metrics
        assert "quality" not in metrics
        assert exp.verdict.decision == "investigate"
        assert all(a.kind == "guardrail_breach" for a in exp.alerts)

    def test_deterministic(self) -> None:
        again = asyncio.run(run_experiment(spec("cand-v1.5-flaky"), log=log(), sinks=[]))
        first = experiment("cand-v1.5-flaky")
        assert again.experiment.id == first.experiment.id
        assert [p.outcome for p in again.pairs] == [p.outcome for p in first.pairs]

    def test_no_pii_in_stored_results(self) -> None:
        result = experiment("cand-v1.5")
        blob = json.dumps(
            {
                "pairs": [p.model_dump(mode="json") for p in result.pairs],
                "examples": result.examples,
                "experiment": result.experiment.model_dump(mode="json"),
            }
        )
        secrets = pii_values(list(requests()))
        assert secrets
        assert not [s for s in secrets if s in blob]

    def test_persistence(self, tmp_path: Path) -> None:
        result = experiment("cand-v1.5-verbose")
        save_experiment(result, tmp_path)
        eid = result.experiment.id
        assert load_experiment(tmp_path, eid) == result.experiment
        assert len(load_pairs(tmp_path, eid)) == len(result.pairs)
        listed = list_experiments(tmp_path)
        assert [s.id for s in listed] == [eid]
        assert listed[0].decision == "investigate"
        idx = result.examples[0]["index"]
        example = load_example(tmp_path, eid, idx)
        assert example is not None
        assert "prod" in example
        assert "shadow" in example
        assert load_example(tmp_path, eid, -1) is None
        for bad in ("../etc", "sx-missing", "nope"):
            with pytest.raises(KeyError):
                load_experiment(tmp_path, bad)

    async def test_stop_rules(self) -> None:
        capped = await run_experiment(spec("cand-v1.5", max_pairs=50), log=log(), sinks=[])
        assert capped.experiment.status == "max_pairs"
        assert capped.experiment.pairs == 50
        stopped = await run_experiment(
            spec("cand-v1.5-flaky", stop_on_critical=True, judge=JudgeConfig(backend="off")),
            log=log(),
            sinks=[],
        )
        assert stopped.experiment.status == "stopped_on_alert"
        assert stopped.experiment.pairs == stopped.experiment.alerts[0].pair_index
        assert stopped.experiment.judge is None
        budget = await run_experiment(
            spec("cand-v1.5", shadow_budget_usd=0.05), log=log(), sinks=[]
        )
        assert budget.experiment.status == "stopped_on_budget"
        assert budget.experiment.arms["shadow"].total_cost_usd <= 0.05
        assert budget.experiment.pairs >= 1

    async def test_leaky_shadow_is_unsafe(self) -> None:
        def leaky(prod, request, snapshot):  # type: ignore[no-untyped-def]
            return prod.backends(None, request.cart_id)

        result = await run_experiment(
            spec("cand-v1.5", max_pairs=200, judge=JudgeConfig(backend="off")),
            log=log(),
            sinks=[],
            shadow_backends=leaky,
        )
        assert result.experiment.verdict.decision == "unsafe_isolation"
        assert result.experiment.isolation.violation_count > 0

    async def test_logged_replay_equals_rerun(self) -> None:
        reqs = list(requests()[:1500])
        recorded = await record_production_log(reqs, seed=7)
        assert recorded.has_responses
        base = {"candidate_version": "cand-v1.5-regressed", "router": RouterConfig(rate=0.4)}
        rerun = await run_experiment(
            ExperimentSpec(traffic=TrafficSpec(n_requests=1500), **base),  # type: ignore[arg-type]
            log=RequestLog.from_requests(reqs),
            sinks=[],
        )
        replay = await run_experiment(
            ExperimentSpec(
                traffic=TrafficSpec(
                    source="log", log_path="mem", prod_mode="logged", n_requests=1500
                ),
                **base,  # type: ignore[arg-type]
            ),
            log=recorded,
            sinks=[],
        )
        assert [(p.outcome, p.prod.passed) for p in rerun.pairs] == [
            (p.outcome, p.prod.passed) for p in replay.pairs
        ]
        assert replay.experiment.arms["prod"].telemetry == "logged"

    async def test_logged_mode_needs_responses(self) -> None:
        s = ExperimentSpec(
            traffic=TrafficSpec(source="log", log_path="mem", prod_mode="logged", n_requests=10)
        )
        with pytest.raises(ExperimentError):
            await run_experiment(s, log=log(), sinks=[])

    def test_spec_validation(self) -> None:
        with pytest.raises(ValueError, match="replays production"):
            TrafficSpec(prod_mode="logged")
        with pytest.raises(ValueError, match="log_path"):
            TrafficSpec(source="log")
        with pytest.raises(ValueError, match="shadow_budget_usd"):
            ExperimentSpec(candidate_version="model:claude-sonnet-5-5")  # live needs a budget
        with pytest.raises(ValueError, match="does-not-exist"):
            ExperimentSpec(candidate_version="does-not-exist")

    async def test_live_candidate_without_key_fails_cleanly(self, data_dir: Path) -> None:
        s = spec("model:claude-sonnet-5-5", shadow_budget_usd=1.0, max_pairs=5)
        with pytest.raises(Exception, match=r"(?i)api key|anthropic"):
            await run_experiment(s, log=log(), sinks=[])


def _body(q: ShadowRequest) -> dict[str, object]:
    return MessageIn(
        message=q.text,
        tenant_id=q.tenant_id,
        cart_id=q.cart_id,
        session_id=q.session_id,
        request_id=q.request_id,
        user_email=q.user_email,
    ).model_dump(exclude_none=True)


class TestProxy:
    async def test_http_round_trip(self) -> None:
        proxy = ShadowProxy(
            ProxyConfig(candidate_version="cand-v1.5-flaky", router=RouterConfig(rate=1.0)),
            sinks=[],
        )
        app = create_proxy_app(proxy)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://proxy") as client:
            assert (await client.get("/healthz")).json() == {"status": "ok"}
            reqs = list(requests()[:60])
            replies = await asyncio.gather(
                *(client.post("/v1/procurement/messages", json=_body(q)) for q in reqs)
            )
            assert all(r.status_code == 200 for r in replies)
            out = replies[0].json()
            assert set(out) == {"request_id", "reply", "cart", "cart_total"}
            await proxy.drain()
            status = (await client.get("/shadow/status", params={"recent": 5})).json()
            bad = await client.post("/v1/procurement/messages", json={"message": ""})
            assert bad.status_code == 422
        c = status["counters"]
        assert c["requests"] == 60
        assert c["prod_errors"] == 0
        assert c["shadow_routed"] == 60
        assert c["shadow_completed"] + c["shadow_failed"] + c["shadow_timed_out"] == 60
        assert status["isolation"]["violation_count"] == 0
        assert len(status["recent_pairs"]) <= 5
        assert sum(status["outcomes"].values()) == c["shadow_completed"]
        blob = json.dumps(status)
        assert not [s for s in pii_values(reqs) if s in blob]

    async def test_crashing_shadow_never_changes_production(self) -> None:
        def crash(request: ShadowRequest, snapshot: list[CartLineRecord]) -> object:
            raise RuntimeError("candidate crashed")

        cfg = ProxyConfig(router=RouterConfig(rate=1.0))
        shadowed = ShadowProxy(cfg, sinks=[], sandbox=crash)
        alone = ShadowProxy(
            cfg.model_copy(update={"router": RouterConfig(rate=1.0, salt="b")}), sinks=[]
        )
        for q in requests()[:40]:
            body = MessageIn.model_validate(_body(q))
            assert (await shadowed.handle(body)) == (await alone.handle(body))
        await shadowed.drain()
        await alone.drain()
        assert shadowed.counters.shadow_failed == 40
        assert shadowed.counters.prod_errors == 0

    async def test_load_shedding(self) -> None:
        proxy = ShadowProxy(ProxyConfig(router=RouterConfig(rate=1.0), max_inflight=1), sinks=[])
        reqs = list(requests()[:30])
        await asyncio.gather(*(proxy.handle(MessageIn.model_validate(_body(q))) for q in reqs))
        await proxy.drain()
        c = proxy.counters
        assert c.shadow_routed == 30
        assert c.shadow_shed > 0
        assert c.shadow_completed + c.shadow_shed + c.shadow_failed + c.shadow_timed_out == 30
        assert c.inflight == 0


class TestCLI:
    def test_info_and_versions(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["info"]) == 0
        assert json.loads(capsys.readouterr().out)["number"] == 10
        assert main(["versions", "--json"]) == 0
        ids = {v["id"] for v in json.loads(capsys.readouterr().out)["versions"]}
        assert "cand-v1.5-regressed" in ids

    def test_traffic_simulate_show(
        self, data_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        out = tmp_path / "log.jsonl"
        assert main(["traffic", "--n", "800", "--with-prod", "--out", str(out)]) == 0
        capsys.readouterr()
        assert RequestLog.read(out).has_responses
        code = main(
            [
                "simulate",
                "--log",
                str(out),
                "--prod-mode",
                "logged",
                "--candidate",
                "cand-v1.5-verbose",
                "--rate",
                "0.5",
                "--alerts-jsonl",
                str(tmp_path / "alerts.jsonl"),
                "--save",
                "--json",
            ]
        )
        result = json.loads(capsys.readouterr().out)
        assert code == 0
        assert result["verdict"]["decision"] == "investigate"
        assert (tmp_path / "alerts.jsonl").read_text().strip()
        assert main(["experiments", "--json"]) == 0
        listed = json.loads(capsys.readouterr().out)
        assert [e["id"] for e in listed] == [result["id"]]
        assert main(["show", result["id"]]) == 0
        assert "verdict" in capsys.readouterr().out
        assert main(["show", "sx-missing"]) != 0

    def test_block_exit_code(self, data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
        code = main(
            ["simulate", "--traffic", "6000", "--rate", "0.3", "--candidate", "cand-v1.5-flaky"]
        )
        assert code == 2
        assert "Block" in capsys.readouterr().out

    def test_calibrate(self, data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["calibrate", "--replicates", "60", "--pairs", "500", "--save", "--json"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert {m["method"] for m in out["methods"]} >= {"betting", "naive_peeking"}
        assert (data_dir / "shadow" / "calibration.json").is_file()

    def test_bad_input(self, data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["simulate", "--candidate", "nope", "--traffic", "100"]) != 0
        assert main(["simulate", "--log", "/does/not/exist.jsonl"]) != 0
