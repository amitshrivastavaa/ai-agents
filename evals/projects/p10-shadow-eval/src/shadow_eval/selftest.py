"""Self-test: every promise of the shadow pipeline, checked against planted truth.

Offline versions plant known behaviour (see :mod:`shadow_eval.versions`), so
each acceptance criterion becomes a check with a known right answer:

==========================  ============================================================
check                       passes when
==========================  ============================================================
router                      the shadowed share of sessions matches the rate (Wilson CI),
                            routing is sticky, monotone in the rate, and salt-independent
pii_never_stored            no raw user id, e-mail or IP appears in any stored record or
                            trajectory
isolation_sandbox           0 production writes from shadow runs, and production's final
                            state is byte-identical to a production-only replay
isolation_leak_detected     a shadow deliberately wired to production backends is caught on
                            every request it writes from, and the verdict is "unsafe"
grader_no_false_failures    no fault-free run is graded as failing; every run with a
                            wrong-supplier, wrong-total or hang fault is
aa_no_alert                 A/A (identical behaviour): no alert on any metric over the budget
regression_detected         a 3-point task-success regression is blocked within the budget
improvement_not_flagged     a better candidate raises no quality alert
latency_guardrail           a slower candidate breaches the latency guardrail, quality does not
                            alert
error_guardrail             a candidate that hangs on 2% of requests breaches the error guardrail
false_alarm_controlled      across A/A replicates the betting test alarms at most α of the time;
                            naive peeking alarms far more often (shown, not required)
vectorised_agrees           the calibration code's vectorised tests equal the streaming ones
logged_replay_matches       replaying production's logged answers gives the same pairs as
                            re-executing production
judge_budget_cap            judge spend never exceeds its budget
alert_delivery              a webhook receives a verifiable signed alert; a failing sink is
                            recorded without stopping the experiment
proxy_never_blocks_prod     behind the live proxy a crashing candidate changes no production
                            response, and every shadow failure is counted
==========================  ============================================================
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from pydantic import BaseModel, ConfigDict

from shadow_eval.alerts import JsonlSink, WebhookSink, verify_signature
from shadow_eval.calibration import CalibrationSpec, run_calibration
from shadow_eval.execute import AgentExecutor
from shadow_eval.experiment import (
    ExperimentResult,
    ExperimentSpec,
    ShadowExperimentSummary,
    TrafficSpec,
    record_production_log,
    run_experiment,
    save_experiment,
    summarize,
)
from shadow_eval.isolation import ProdState, fork_cart
from shadow_eval.judge import JudgeConfig
from shadow_eval.pii import pii_values
from shadow_eval.proxy import MessageIn, ProxyConfig, ShadowProxy
from shadow_eval.router import RouterConfig, TrafficRouter
from shadow_eval.sequential import (
    MSPRT,
    BettingTest,
    EBConfidenceSequence,
    NaivePeekingTest,
    betting_first_rejection,
    eb_cs_bounds,
    msprt_first_rejection,
    naive_first_rejection,
)
from shadow_eval.traffic import RequestLog, ShadowRequest, generate_traffic
from shadow_eval.versions import get_version


class ShadowCheck(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    passed: bool
    detail: str
    metrics: dict[str, Any] = {}


class ShadowSelfTest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    created_at: datetime
    duration_s: float
    quick: bool
    traffic_requests: int
    checks: list[ShadowCheck]
    experiments: list[ShadowExperimentSummary]

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)


def _plain(value: Any) -> Any:
    """NumPy scalars (from the vectorised code) as plain Python values, for JSON."""
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return value


def _check(name: str, passed: bool, detail: str, **metrics: Any) -> ShadowCheck:
    return ShadowCheck(name=name, passed=bool(passed), detail=detail, metrics=_plain(metrics))


# ── individual checks ─────────────────────────────────────────────────────


def check_router() -> ShadowCheck:
    units = [f"ses_{k:07d}" for k in range(100_000)]

    def picked(rate: float, salt: str) -> set[str]:
        r = TrafficRouter(RouterConfig(rate=rate, salt=salt, unit="request"))
        return {u for u in units if r.bucket(u) < round(rate * 10_000)}

    five = picked(0.05, "shadow-1")
    ten = picked(0.10, "shadow-1")
    other = picked(0.05, "shadow-2")
    share = len(five) / len(units)
    from evalkit.stats.intervals import wilson_interval

    ci = wilson_interval(len(five), len(units), 0.999)
    monotone = five <= ten
    overlap = len(five & other) / len(units)
    reqs = generate_traffic(3000, seed=11)
    router = TrafficRouter(RouterConfig(rate=0.3))
    decisions: dict[str, set[bool]] = {}
    for q in reqs:
        decisions.setdefault(q.session_id, set()).add(router.routes(q))
    sticky = sum(len(d) > 1 for d in decisions.values())
    ok = ci.lower <= 0.05 <= ci.upper and monotone and sticky == 0 and overlap < 0.005
    return _check(
        "router",
        ok,
        f"5% target → {share:.2%} of 100,000 units (99.9% CI {ci.lower:.2%}–{ci.upper:.2%}); "
        f"5% ⊂ 10%: {monotone}; sticky violations {sticky}; overlap of two salts {overlap:.2%} "
        "(independent ≈ 0.25%)",
        share=share,
        monotone=monotone,
        sticky_violations=sticky,
        salt_overlap=overlap,
    )


def check_pii(results: list[ExperimentResult], requests: list[ShadowRequest]) -> ShadowCheck:
    secrets = pii_values(requests)
    blob = "".join(
        json.dumps(
            {
                "pairs": [p.model_dump(mode="json") for p in r.pairs],
                "examples": r.examples,
                "experiment": r.experiment.model_dump(mode="json"),
            }
        )
        for r in results
    )
    leaked = sorted(v for v in secrets if v in blob)
    return _check(
        "pii_never_stored",
        not leaked and bool(secrets),
        f"{len(secrets):,} distinct personal values in the traffic; {len(leaked)} found in "
        f"{len(blob) / 1e6:.1f} MB of stored records and trajectories",
        personal_values=len(secrets),
        leaked=len(leaked),
    )


async def check_isolation(n_requests: int) -> tuple[ShadowCheck, ShadowCheck]:
    log = RequestLog.from_requests(generate_traffic(n_requests, seed=21))
    spec = ExperimentSpec(
        candidate_version="cand-v1.5-regressed",
        traffic=TrafficSpec(n_requests=n_requests, seed=21),
        router=RouterConfig(rate=0.3),
        execute_unrouted=True,
        judge=JudgeConfig(backend="off"),
        keep_examples=0,
    )
    shadowed = await run_experiment(spec, log=log, sinks=[])
    # Production alone over the same traffic: the end state must be identical.
    prod_only = ProdState()
    executor = AgentExecutor(
        get_version(spec.prod_version), arm="prod", seed=spec.seed, inline=True
    )
    for q in log.records:
        req = q.request
        await executor.run(
            req, prod_only.backends(None, req.cart_id), fork_cart(prod_only, req.cart_id)
        )
    same = prod_only.fingerprint() == shadowed.experiment.isolation.prod_fingerprint
    iso = shadowed.experiment.isolation
    shadow_writes = sum(
        1 for p in shadowed.pairs if len(p.shadow.cart_after) > len(p.shadow.cart_before)
    )
    sandbox = _check(
        "isolation_sandbox",
        iso.clean and same and iso.shadow_runs_audited == shadowed.experiment.pairs,
        f"{iso.shadow_runs_audited:,} shadow runs audited ({shadow_writes:,} of them wrote to "
        f"their sandboxed cart), {iso.violation_count} production writes from shadow runs; "
        f"production state after {n_requests:,} requests identical to a production-only replay: "
        f"{same}",
        audited=iso.shadow_runs_audited,
        sandbox_writes=shadow_writes,
        violations=iso.violation_count,
        identical_to_prod_only=same,
    )

    def leaky(prod: ProdState, request: ShadowRequest, snapshot: list[Any]) -> Any:
        return prod.backends(None, request.cart_id)  # the planted misconfiguration

    leaked = await run_experiment(spec, log=log, sinks=[], shadow_backends=leaky)
    liso = leaked.experiment.isolation
    writers = sum(1 for p in leaked.pairs if len(p.shadow.cart_after) > len(p.shadow.cart_before))
    leak = _check(
        "isolation_leak_detected",
        liso.violation_count == writers > 0
        and leaked.experiment.verdict.decision == "unsafe_isolation",
        f"shadow wired to production backends: {writers:,} shadow runs wrote, "
        f"{liso.violation_count:,} violations recorded; verdict "
        f"{leaked.experiment.verdict.decision!r}",
        writing_runs=writers,
        violations=liso.violation_count,
    )
    return sandbox, leak


def check_grader(results: list[ExperimentResult]) -> ShadowCheck:
    clean = clean_failed = 0
    must_fail = {"wrong_supplier", "garble_total", "loop_abort", "duplicate_add"}
    fired: dict[str, list[int]] = {}
    for r in results:
        p = r.experiment.planted
        if p is None:
            continue
        clean += p.clean_runs
        clean_failed += p.clean_runs_failed
        for fault, d in p.by_fault.items():
            acc = fired.setdefault(fault, [0, 0])
            acc[0] += d["runs"]
            acc[1] += d["failed"]
    caught = {f: v for f, v in fired.items() if f in must_fail}
    ok = clean > 0 and clean_failed == 0 and all(v[0] == v[1] for v in caught.values()) and caught
    parts = ", ".join(f"{f} {v[1]}/{v[0]}" for f, v in sorted(fired.items()))
    return _check(
        "grader_no_false_failures",
        bool(ok),
        f"{clean:,} fault-free runs, {clean_failed} graded failing; faulty runs graded failing: "
        f"{parts} (skip_dea_note only bites on controlled items)",
        clean_runs=clean,
        clean_failed=clean_failed,
        by_fault={f: {"runs": v[0], "failed": v[1]} for f, v in fired.items()},
    )


def _alerts(r: ExperimentResult) -> dict[str, int]:
    return {a.metric: a.pair_index for a in r.experiment.alerts}


def check_calibration(quick: bool) -> tuple[ShadowCheck, ShadowCheck]:
    spec = CalibrationSpec(replicates=500 if quick else 2000, n_pairs=5000, seed=7)
    cal = run_calibration(spec)
    by = {m.method: m for m in cal.methods}
    bet, naive = by["betting"], by["naive_peeking"]
    fa = _check(
        "false_alarm_controlled",
        bet.false_alarm.value <= spec.alpha and naive.false_alarm.value > spec.alpha,
        f"A/A, {spec.replicates:,} replicates × {spec.n_pairs:,} pairs at α={spec.alpha}: betting "
        f"{bet.false_alarm.value:.2%} (CI {bet.false_alarm.lower:.2%}–"
        f"{bet.false_alarm.upper:.2%}); mSPRT {by['msprt'].false_alarm.value:.2%}; naive peeking "
        f"{naive.false_alarm.value:.2%}; betting detects the regression in "
        f"{bet.detection.value:.0%} of replicates (median {bet.median_pairs_to_detect:,.0f} pairs)",
        betting_false_alarm=bet.false_alarm.value,
        naive_false_alarm=naive.false_alarm.value,
        msprt_false_alarm=by["msprt"].false_alarm.value,
        betting_detection=bet.detection.value,
        median_pairs=bet.median_pairs_to_detect,
    )
    gen = np.random.default_rng(3)
    x = np.where(
        gen.random((25, 3000)) < 0.06, 0.0, np.where(gen.random((25, 3000)) < 0.03, 1.0, 0.5)
    )
    vec = {
        "betting": betting_first_rejection(x, m0=0.5, alternative="less", alpha=0.02),
        "msprt": msprt_first_rejection(x, m0=0.5, alternative="less", alpha=0.02),
        "naive": naive_first_rejection(x, m0=0.5, alternative="less", alpha=0.02, look_every=50),
    }
    lows, highs = eb_cs_bounds(x, alpha=0.02)
    mismatches = 0
    for r in range(x.shape[0]):
        tests: dict[str, Any] = {
            "betting": BettingTest(m0=0.5, alternative="less", alpha=0.02),
            "msprt": MSPRT(m0=0.5, alternative="less", alpha=0.02),
            "naive": NaivePeekingTest(m0=0.5, alternative="less", alpha=0.02, look_every=50),
        }
        cs = EBConfidenceSequence(alpha=0.02)
        for v in x[r]:
            for t in tests.values():
                t.update(float(v))
            cs.update(float(v))
        for name, t in tests.items():
            mismatches += (t.rejected_at or 0) != int(vec[name][r])
        mismatches += abs(cs.lower - lows[r, -1]) > 1e-9 or abs(cs.upper - highs[r, -1]) > 1e-9
    agree = _check(
        "vectorised_agrees",
        mismatches == 0,
        f"25 streams × 3,000 pairs: {mismatches} disagreements between streaming and vectorised "
        "betting, mSPRT, naive and confidence-sequence code",
        mismatches=mismatches,
    )
    return fa, agree


async def check_logged_replay(n_requests: int) -> ShadowCheck:
    reqs = generate_traffic(n_requests, seed=31)
    log = await record_production_log(reqs, seed=7)
    base = {
        "candidate_version": "cand-v1.5-regressed",
        "router": RouterConfig(rate=0.25),
        "judge": JudgeConfig(backend="off"),
        "keep_examples": 0,
    }
    rerun = await run_experiment(
        ExperimentSpec(traffic=TrafficSpec(n_requests=n_requests, seed=31), **base),
        log=RequestLog.from_requests(reqs),
        sinks=[],
    )
    with_log_path = TrafficSpec(
        source="log", log_path="recorded", prod_mode="logged", n_requests=n_requests
    )
    replay = await run_experiment(ExperimentSpec(traffic=with_log_path, **base), log=log, sinks=[])

    def key(r: ExperimentResult) -> list[tuple[str, str, bool | None, bool | None]]:
        return [(p.request.request_id, p.outcome, p.prod.passed, p.shadow.passed) for p in r.pairs]

    same = key(rerun) == key(replay)
    q1 = next(m for m in rerun.experiment.monitors if m.config.metric == "quality")
    q2 = next(m for m in replay.experiment.monitors if m.config.metric == "quality")
    return _check(
        "logged_replay_matches",
        same and q1.estimate == q2.estimate and len(rerun.pairs) > 0,
        f"{len(rerun.pairs):,} pairs: logged-production replay and production re-execution give "
        f"identical outcomes: {same}; quality Δ {q1.estimate} vs {q2.estimate}",
        pairs=len(rerun.pairs),
        identical=same,
    )


async def check_judge_budget(log: RequestLog) -> ShadowCheck:
    budget = 0.01
    r = await run_experiment(
        ExperimentSpec(
            candidate_version="cand-v1.5",
            traffic=TrafficSpec(n_requests=len(log)),
            judge=JudgeConfig(rate=0.5, budget_usd=budget),
            keep_examples=0,
            max_pairs=400,
        ),
        log=log,
        sinks=[],
    )
    j = r.experiment.judge
    assert j is not None
    ok = j.spent_usd <= budget and j.exhausted_at_pair is not None and j.judged > 0
    return _check(
        "judge_budget_cap",
        ok,
        f"budget ${budget:.2f}: {j.judged} pairs judged, ${j.spent_usd:.4f} spent, sampling "
        f"stopped at pair {j.exhausted_at_pair}",
        judged=j.judged,
        spent=j.spent_usd,
        exhausted_at=j.exhausted_at_pair,
    )


async def check_alert_delivery(log: RequestLog, tmp: Path) -> ShadowCheck:
    received: list[tuple[bytes, str]] = []
    secret = "selftest-webhook-secret"  # noqa: S105 - a throwaway key for a mock receiver

    def handler(request: httpx.Request) -> httpx.Response:
        received.append((request.content, request.headers.get("x-shadow-signature", "")))
        return httpx.Response(204)

    def broken(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("receiver down")

    sinks = [
        WebhookSink(
            "https://alerts.example/hook", secret=secret, transport=httpx.MockTransport(handler)
        ),
        WebhookSink("https://down.example/hook", transport=httpx.MockTransport(broken)),
        JsonlSink(tmp / "alerts.jsonl"),
    ]
    r = await run_experiment(
        ExperimentSpec(
            candidate_version="cand-v1.5-verbose",
            traffic=TrafficSpec(n_requests=len(log)),
            judge=JudgeConfig(backend="off"),
            keep_examples=0,
        ),
        log=log,
        sinks=sinks,  # type: ignore[arg-type]
    )
    alerts = r.experiment.alerts
    verified = all(verify_signature(secret, sig, body) for body, sig in received)
    failed_recorded = all(
        any(d.sink.startswith("webhook:down") and not d.ok for d in a.deliveries) for a in alerts
    )
    lines = (
        (tmp / "alerts.jsonl").read_text().splitlines() if (tmp / "alerts.jsonl").exists() else []
    )
    ok = (
        bool(alerts) and len(received) == len(alerts) == len(lines) and verified and failed_recorded
    )
    return _check(
        "alert_delivery",
        ok,
        f"{len(alerts)} alert(s); webhook received {len(received)} with valid signatures: "
        f"{verified}; failing sink recorded on every alert: {failed_recorded}; JSONL lines "
        f"{len(lines)}; experiment ran to the end ({r.experiment.pairs:,} pairs)",
        alerts=len(alerts),
        delivered=len(received),
    )


async def check_proxy(requests: list[ShadowRequest]) -> ShadowCheck:
    def crash(request: ShadowRequest, snapshot: list[Any]) -> Any:
        raise RuntimeError("candidate crashed")

    shadowed = ShadowProxy(
        ProxyConfig(candidate_version="cand-v1.5", router=RouterConfig(rate=1.0)),
        sinks=[],
        sandbox=crash,
    )
    alone = ShadowProxy(
        ProxyConfig(candidate_version="cand-v1.5", router=RouterConfig(rate=1.0, salt="x")),
        sinks=[],
    )
    differ = 0
    for q in requests:
        body = MessageIn(
            message=q.text,
            tenant_id=q.tenant_id,
            cart_id=q.cart_id,
            session_id=q.session_id,
            request_id=q.request_id,
            user_email=q.user_email,
        )
        a = await shadowed.handle(body)
        b = await alone.handle(body)
        differ += a.model_dump() != b.model_dump()
    await shadowed.drain()
    await alone.drain()
    c = shadowed.counters
    iso = alone.audit.report() if alone.audit else None
    ok = (
        differ == 0
        and c.shadow_failed == c.shadow_routed == len(requests)
        and c.prod_errors == 0
        and iso is not None
        and iso.clean
        and alone.counters.shadow_completed == len(requests)
    )
    return _check(
        "proxy_never_blocks_prod",
        ok,
        f"{len(requests)} requests through the live proxy with every one shadowed: a candidate "
        f"that always crashes changed {differ} production responses ({c.shadow_failed} shadow "
        f"failures counted, 0 surfaced); a healthy candidate completed "
        f"{alone.counters.shadow_completed} shadow runs with "
        f"{iso.violation_count if iso else '?'} isolation violations",
        differing_responses=differ,
        shadow_failed=c.shadow_failed,
    )


# ── orchestration ─────────────────────────────────────────────────────────


async def run_selftest_async(
    *,
    quick: bool = False,
    data_dir: Path | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> ShadowSelfTest:
    started = time.perf_counter()
    n = 40_000 if quick else 100_000
    say = on_progress or (lambda _msg: None)
    checks: list[ShadowCheck] = []

    say("router")
    checks.append(check_router())

    say("traffic")
    requests = generate_traffic(n, seed=7)
    log = RequestLog.from_requests(requests)

    def spec(candidate: str, **kw: Any) -> ExperimentSpec:
        return ExperimentSpec(
            name=f"self-test: {candidate}",
            candidate_version=candidate,
            traffic=TrafficSpec(n_requests=n, seed=7),
            **kw,
        )

    results: dict[str, ExperimentResult] = {}
    for cand, kw in (
        ("cand-v1.5", {}),
        ("cand-v1.5-regressed", {"stop_on_critical": True}),
        ("cand-v1.5-fixed", {}),
        ("cand-v1.5-slow", {"max_pairs": 2000}),
        ("cand-v1.5-flaky", {"stop_on_critical": True}),
    ):
        say(f"experiment {cand}")
        results[cand] = await run_experiment(spec(cand, **kw), log=log, sinks=[])

    aa = results["cand-v1.5"]
    reg = results["cand-v1.5-regressed"]
    fixed = results["cand-v1.5-fixed"]
    slow = results["cand-v1.5-slow"]
    flaky = results["cand-v1.5-flaky"]
    budget_pairs = aa.experiment.pairs

    checks.append(check_pii(list(results.values()), requests))
    say("isolation")
    checks.extend(await check_isolation(4000 if quick else 8000))
    checks.append(check_grader(list(results.values())))

    aa_alerts = _alerts(aa)
    checks.append(
        _check(
            "aa_no_alert",
            not aa_alerts and aa.experiment.verdict.decision != "block",
            f"A/A over {aa.experiment.pairs:,} pairs ({n:,} requests): "
            f"alerts {aa_alerts or 'none'}; "
            f"verdict {aa.experiment.verdict.decision!r}",
            pairs=aa.experiment.pairs,
            alerts=len(aa_alerts),
        )
    )
    reg_alert = next((a for a in reg.experiment.alerts if a.metric == "quality"), None)
    truth = (
        reg.experiment.arms["shadow"].pass_rate.value - reg.experiment.arms["prod"].pass_rate.value
    )
    checks.append(
        _check(
            "regression_detected",
            reg_alert is not None and reg_alert.pair_index <= budget_pairs,
            (
                f"3-point regression blocked at pair {reg_alert.pair_index:,} of a "
                f"{budget_pairs:,}-pair budget (traffic time {reg_alert.traffic_time:%a %H:%M}); "
                f"estimate {reg_alert.estimate * 100:+.1f} pts (CS {reg_alert.lower * 100:+.1f} "
                f"to {reg_alert.upper * 100:+.1f}); observed pass-rate gap {truth * 100:+.1f} pts"
                if reg_alert is not None
                and reg_alert.estimate is not None
                and reg_alert.traffic_time is not None
                else f"no quality alert within {budget_pairs:,} pairs"
            ),
            alert_pair=reg_alert.pair_index if reg_alert else None,
            budget_pairs=budget_pairs,
        )
    )
    fq = next(m for m in fixed.experiment.monitors if m.config.metric == "quality")
    checks.append(
        _check(
            "improvement_not_flagged",
            "quality" not in _alerts(fixed) and (fq.estimate or 0) > 0,
            f"better candidate: Δ {fq.estimate * 100 if fq.estimate is not None else 0:+.2f} pts "
            f"(CS {fq.lower * 100:+.2f} to {fq.upper * 100:+.2f}), status {fq.status!r}, "
            f"verdict {fixed.experiment.verdict.decision!r}",
            delta=fq.estimate,
            status=fq.status,
        )
    )
    sa = _alerts(slow)
    checks.append(
        _check(
            "latency_guardrail",
            "latency" in sa and "quality" not in sa and "errors" not in sa,
            f"slower candidate: alerts {sa}; median latency "
            f"{slow.experiment.arms['prod'].latency_p50_ms / 1000:.1f}s → "
            f"{slow.experiment.arms['shadow'].latency_p50_ms / 1000:.1f}s",
            alerts=sa,
        )
    )
    fa = _alerts(flaky)
    checks.append(
        _check(
            "error_guardrail",
            "errors" in fa,
            f"candidate hanging on 2% of requests: alerts {fa}; shadow error rate "
            f"{flaky.experiment.arms['shadow'].error_rate.value:.1%}",
            alerts=fa,
        )
    )
    say("calibration")
    checks.extend(check_calibration(quick))
    say("logged replay")
    checks.append(await check_logged_replay(3000 if quick else 6000))
    small = RequestLog(log.records[:8000], source="synthetic")
    checks.append(await check_judge_budget(small))
    say("alerts")
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        checks.append(await check_alert_delivery(small, Path(td)))
    say("proxy")
    checks.append(await check_proxy(requests[:120]))

    if data_dir is not None:
        for r in results.values():
            save_experiment(r, data_dir)
    return ShadowSelfTest(
        created_at=datetime.now(UTC),
        duration_s=round(time.perf_counter() - started, 2),
        quick=quick,
        traffic_requests=n,
        checks=checks,
        experiments=[summarize(r.experiment) for r in results.values()],
    )


def run_selftest(**kwargs: Any) -> ShadowSelfTest:
    return asyncio.run(run_selftest_async(**kwargs))


def selftest_path(data_dir: Path) -> Path:
    return data_dir / "shadow" / "selftest.json"


def save_selftest(result: ShadowSelfTest, data_dir: Path) -> Path:
    path = selftest_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(result.model_dump_json(), encoding="utf-8")
    tmp.replace(path)
    return path


def load_selftest(data_dir: Path) -> ShadowSelfTest | None:
    path = selftest_path(data_dir)
    if not path.is_file():
        return None
    return ShadowSelfTest.model_validate_json(path.read_bytes())
