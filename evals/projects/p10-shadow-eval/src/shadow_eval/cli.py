"""``shadow-eval`` — shadow traffic online eval from the command line.

Offline everything runs against scripted agent versions (no API key, no
network). Typical use::

    shadow-eval simulate --traffic 100000 --rate 0.05 --candidate cand-v1.5-regressed
    shadow-eval traffic --n 5000 --with-prod --out prod-log.jsonl
    shadow-eval simulate --log prod-log.jsonl --prod-mode logged --candidate cand-v1.5
    shadow-eval calibrate --save
    shadow-eval selftest --save
    shadow-eval proxy --port 8010 --candidate cand-v1.5 --rate 0.05

``simulate`` exits 2 when the verdict is *block* and 3 when shadow traffic
touched production state, so it can gate a deployment pipeline.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from evalkit.config import get_settings
from evalkit.logging import configure_logging
from shadow_eval import PROJECT
from shadow_eval.alerts import AlertSink, JsonlSink, LogSink, WebhookSink
from shadow_eval.calibration import (
    CalibrationSpec,
    run_calibration,
    save_calibration,
    spec_from_experiments,
)
from shadow_eval.execute import ExecutionError
from shadow_eval.experiment import (
    ExperimentError,
    ExperimentSpec,
    ShadowExperiment,
    TrafficSpec,
    list_experiments,
    load_experiment,
    record_production_log,
    run_experiment,
    save_experiment,
)
from shadow_eval.judge import JudgeConfig
from shadow_eval.metrics import MonitorConfigSet
from shadow_eval.router import RouterConfig
from shadow_eval.selftest import run_selftest, save_selftest
from shadow_eval.traffic import RequestLog, generate_traffic, traffic_mix
from shadow_eval.versions import FAULT_DESCRIPTIONS, VERSIONS, VersionError

OFFLINE_NOTE = (
    "Offline: both arms are the real procurement assistant driven by scripted versions with "
    "planted faults; latency and token telemetry are simulated (labelled), not measured."
)


def _print(obj: Any) -> None:
    json.dump(obj, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")


def _data_dir(arg: str | None) -> Path:
    return Path(arg) if arg else get_settings().data_dir


def _sinks(args: argparse.Namespace) -> list[AlertSink]:
    sinks: list[AlertSink] = [LogSink()]
    if args.alerts_jsonl:
        sinks.append(JsonlSink(Path(args.alerts_jsonl)))
    if args.webhook:
        secret = os.environ.get(args.webhook_secret_env) if args.webhook_secret_env else None
        sinks.append(WebhookSink(args.webhook, secret=secret, format=args.webhook_format))
    return sinks


def _render(exp: ShadowExperiment) -> None:
    print(f"experiment  {exp.id}   ({exp.duration_s:.1f}s)")
    print(
        f"versions    prod {exp.prod_version.id}  vs  shadow {exp.candidate_version.id}"
        f"   ({exp.arms['shadow'].telemetry} telemetry)"
    )
    r = exp.routing
    print(
        f"traffic     {exp.requests_seen:,} requests ({exp.traffic_source}); "
        f"{r.shadowed_units:,} of "
        f"{r.units:,} sessions shadowed ({r.unit_share:.2%}, target {r.rate:.0%}) → "
        f"{exp.pairs:,} pairs   [{exp.status}]"
    )
    o = exp.outcomes
    print(
        f"outcomes    shadow better {o['win']:,} · worse {o['loss']:,} · same {o['tie']:,}"
        + (f" · ungradeable {o['ungradeable']:,}" if o["ungradeable"] else "")
    )
    for arm in ("prod", "shadow"):
        st = exp.arms[arm]
        print(
            f"  {arm:6s}    pass {st.pass_rate.value:.2%} [{st.pass_rate.lower:.2%}, "
            f"{st.pass_rate.upper:.2%}] · errors {st.error_rate.value:.2%} · latency p50 "
            f"{st.latency_p50_ms / 1000:.1f}s p95 {st.latency_p95_ms / 1000:.1f}s · "
            f"${st.mean_cost_usd:.5f}/request"
        )
    print("monitors")
    for m in exp.monitors:
        cfg = m.config
        if m.estimate is None:
            est = "—"
        elif cfg.shape == "paired_difference":
            est = f"Δ {m.estimate * 100:+.2f} pts [{m.lower * 100:+.2f}, {m.upper * 100:+.2f}]"
        else:
            est = f"{m.estimate:.1%} worse >{cfg.tolerance:.0%} [{m.lower:.1%}, {m.upper:.1%}]"
        when = (
            f" at pair {m.alert_at:,}"
            if m.alert_at
            else (f" since pair {m.safe_at:,}" if m.safe_at else "")
        )
        print(
            f"  {cfg.label:17s} n={m.n:>6,}  {est:42s} e=10^{m.e_value_log10:5.1f}  "
            f"{m.status}{when}"
        )
    iso = exp.isolation
    print(
        f"isolation   {iso.shadow_runs_audited:,} shadow runs audited, "
        f"{iso.violation_count} production writes from shadow"
    )
    if exp.judge is not None:
        j = exp.judge
        print(
            f"judge       {j.judged:,} judged "
            f"({j.cost_kind} ${j.spent_usd:.4f} of ${j.budget_usd:.2f}): "
            f"shadow preferred {j.prefer_shadow}, production {j.prefer_prod}, ties {j.ties}"
        )
    for a in exp.alerts:
        print(f"ALERT [{a.severity}] {a.message}")
    print(f"verdict     {exp.verdict.headline}")
    for reason in exp.verdict.reasons:
        print(f"            · {reason}")
    if exp.planted is not None:
        print(OFFLINE_NOTE)


def _exit_code(exp: ShadowExperiment) -> int:
    if exp.verdict.decision == "unsafe_isolation":
        return 3
    if exp.verdict.decision == "block":
        return 2
    return 0


def cmd_simulate(args: argparse.Namespace) -> int:
    traffic = (
        TrafficSpec(
            source="log",
            log_path=args.log,
            prod_mode=args.prod_mode,
            n_requests=args.traffic or 2_000_000,
        )
        if args.log
        else TrafficSpec(n_requests=args.traffic or 100_000, seed=args.traffic_seed)
    )
    spec = ExperimentSpec(
        name=args.name or "",
        prod_version=args.prod,
        candidate_version=args.candidate,
        traffic=traffic,
        router=RouterConfig(rate=args.rate, salt=args.salt, unit=args.unit),
        monitors=MonitorConfigSet(
            quality_alpha=args.alpha,
            quality_margin=args.margin,
            safe_margin=args.safe_margin,
            latency_tolerance=args.latency_tolerance,
            cost_tolerance=args.cost_tolerance,
        ),
        judge=JudgeConfig(backend=args.judge, rate=args.judge_rate, budget_usd=args.judge_budget),
        seed=args.seed,
        max_pairs=args.max_pairs,
        shadow_budget_usd=args.shadow_budget,
        stop_on_critical=args.stop_on_critical,
    )

    def progress(_phase: str, done: int, total: int) -> None:
        if not args.json and sys.stderr.isatty():
            sys.stderr.write(f"\r{done:,}/{total:,} requests")
            sys.stderr.flush()

    result = asyncio.run(run_experiment(spec, sinks=_sinks(args), on_progress=progress))
    if not args.json and sys.stderr.isatty():
        sys.stderr.write("\n")
    if args.save:
        path = save_experiment(result, _data_dir(args.data_dir))
        if not args.json:
            print(f"saved to {path}")
    exp = result.experiment
    if args.json:
        _print(exp.model_dump(mode="json"))
    else:
        _render(exp)
    return _exit_code(exp)


def cmd_traffic(args: argparse.Namespace) -> int:
    requests = generate_traffic(args.n, seed=args.seed)
    log = (
        asyncio.run(record_production_log(requests, version=args.prod, seed=args.seed))
        if args.with_prod
        else RequestLog.from_requests(requests)
    )
    if args.out:
        log.write(Path(args.out))
    mix = traffic_mix(requests)
    if args.json:
        _print(mix)
    else:
        for k, v in mix.items():
            print(f"{k:22s} {v:.3f}" if isinstance(v, float) else f"{k:22s} {v}")
        if args.out:
            kind = "with production responses" if args.with_prod else "requests only"
            print(f"wrote {len(log):,} records ({kind}) to {args.out}")
    return 0


def cmd_versions(args: argparse.Namespace) -> int:
    if args.json:
        _print(
            {
                "versions": [v.model_dump(mode="json") for v in VERSIONS.values()],
                "faults": FAULT_DESCRIPTIONS,
            }
        )
        return 0
    for v in VERSIONS.values():
        faults = ", ".join(f"{k} {r:.0%}" for k, r in v.faults.items()) or "none"
        t = v.telemetry
        print(f"{v.id:22s} {v.label}")
        print(
            f"{'':22s} faults: {faults}; {t.billing_model}, ttft {t.ttft_ms:.0f}ms, "
            f"{t.thinking_tokens} reasoning tokens/turn"
        )
    print("live: model:<id> (needs ANTHROPIC_API_KEY and --shadow-budget)")
    return 0


def cmd_experiments(args: argparse.Namespace) -> int:
    items = list_experiments(_data_dir(args.data_dir))
    if args.json:
        _print([i.model_dump(mode="json") for i in items])
        return 0
    if not items:
        print("no saved experiments (run `shadow-eval simulate --save`)")
    for i in items:
        delta = f"{i.quality_delta * 100:+.2f} pts" if i.quality_delta is not None else "—"
        print(
            f"{i.id}  {i.created_at:%Y-%m-%d %H:%M}  {i.candidate_version:22s} "
            f"{i.pairs:>6,} pairs  Δ {delta:>10s}  {i.decision}"
        )
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    try:
        exp = load_experiment(_data_dir(args.data_dir), args.id)
    except KeyError:
        print(f"no experiment {args.id!r}", file=sys.stderr)
        return 1
    if args.json:
        _print(exp.model_dump(mode="json"))
    else:
        _render(exp)
    return 0


def cmd_calibrate(args: argparse.Namespace) -> int:
    data = _data_dir(args.data_dir)
    overrides: dict[str, object] = {
        "replicates": args.replicates,
        "n_pairs": args.pairs,
        "alpha": args.alpha,
        "seed": args.seed,
    }
    if args.from_aa or args.from_regression:
        try:
            aa = load_experiment(data, args.from_aa) if args.from_aa else None
            reg = load_experiment(data, args.from_regression) if args.from_regression else None
        except KeyError as exc:
            print(f"no experiment {exc}", file=sys.stderr)
            return 1
        spec = spec_from_experiments(aa, reg, **overrides)
    else:
        spec = CalibrationSpec.model_validate(overrides)
    result = run_calibration(spec)
    if args.save:
        save_calibration(result, data)
    if args.json:
        _print(result.model_dump(mode="json"))
        return 0
    print(
        f"{spec.replicates:,} replicates × {spec.n_pairs:,} pairs, α={spec.alpha}; A/A per-side "
        f"discordance {spec.q_aa:.4f}; regression Δ {spec.effect * 100:+.2f} pts ({spec.source})"
    )
    print(f"{'method':36s} {'valid':12s} {'false alarms (A/A)':26s} {'detected':9s} median p90")
    for m in result.methods:
        fa = m.false_alarm
        med = f"{m.median_pairs_to_detect:,.0f}" if m.median_pairs_to_detect else "—"
        p90 = f"{m.p90_pairs_to_detect:,.0f}" if m.p90_pairs_to_detect else "—"
        print(
            f"{m.label:36s} {m.anytime_valid:12s} {fa.value:6.2%} [{fa.lower:.2%}, {fa.upper:.2%}]"
            f"   {m.detection.value:6.1%}  {med:>6s} {p90:>6s}"
        )
    return 0


def cmd_selftest(args: argparse.Namespace) -> int:
    def say(msg: str) -> None:
        if not args.json:
            print(f"… {msg}", file=sys.stderr)

    data = _data_dir(args.data_dir)
    result = run_selftest(quick=args.quick, data_dir=data if args.save else None, on_progress=say)
    if args.save:
        save_selftest(result, data)
    if args.json:
        _print(result.model_dump(mode="json") | {"passed": result.passed})
    else:
        for c in result.checks:
            print(f"{'PASS' if c.passed else 'FAIL'}  {c.name:26s} {c.detail}")
        n_ok = sum(c.passed for c in result.checks)
        print(f"{n_ok}/{len(result.checks)} checks passed in {result.duration_s:.0f}s")
        print(OFFLINE_NOTE)
    return 0 if result.passed else 1


def cmd_proxy(args: argparse.Namespace) -> int:
    import uvicorn

    from shadow_eval.proxy import ProxyConfig, ShadowProxy, create_proxy_app

    proxy = ShadowProxy(
        ProxyConfig(
            prod_version=args.prod,
            candidate_version=args.candidate,
            router=RouterConfig(rate=args.rate, salt=args.salt),
            judge=JudgeConfig(
                backend=args.judge, rate=args.judge_rate, budget_usd=args.judge_budget
            ),
            seed=args.seed,
            max_inflight=args.max_inflight,
        ),
        sinks=_sinks(args),
    )
    uvicorn.run(create_proxy_app(proxy), host=args.host, port=args.port, log_level="info")
    return 0


def _alert_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--alerts-jsonl", help="append alerts to this JSONL file")
    p.add_argument("--webhook", help="POST alerts to this URL")
    p.add_argument("--webhook-format", choices=["json", "slack"], default="json")
    p.add_argument(
        "--webhook-secret-env",
        help="name of the environment variable holding the HMAC signing secret",
    )


def _judge_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--judge", choices=["rubric", "llm", "off"], default="rubric")
    p.add_argument("--judge-rate", type=float, default=0.1)
    p.add_argument("--judge-budget", type=float, default=2.0, help="USD cap on judge spend")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="shadow-eval", description=PROJECT.title)
    parser.add_argument("--data-dir", help="artefact directory (default: EVALKIT_DATA_DIR)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("info", help="print project metadata as JSON")

    p = sub.add_parser("versions", help="list agent versions and planted faults")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("simulate", aliases=["run"], help="run a shadow experiment")
    p.add_argument("--candidate", default="cand-v1.5")
    p.add_argument("--prod", default="prod-v1.4")
    p.add_argument("--traffic", type=int, help="synthetic requests (default 100,000) or log cap")
    p.add_argument("--traffic-seed", type=int, default=7)
    p.add_argument("--log", help="replay this JSONL request log instead of synthetic traffic")
    p.add_argument("--prod-mode", choices=["rerun", "logged"], default="rerun")
    p.add_argument("--rate", type=float, default=0.05)
    p.add_argument("--salt", default="shadow-1")
    p.add_argument("--unit", choices=["session", "user", "tenant", "request"], default="session")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--alpha", type=float, default=0.02, help="task-success α (one-sided)")
    p.add_argument("--margin", type=float, default=0.0, help="tolerated regression (Δ units)")
    p.add_argument("--safe-margin", type=float, default=0.01)
    p.add_argument("--latency-tolerance", type=float, default=0.10)
    p.add_argument("--cost-tolerance", type=float, default=0.10)
    _judge_args(p)
    p.add_argument("--max-pairs", type=int)
    p.add_argument("--shadow-budget", type=float, help="USD cap on shadow spend (live)")
    p.add_argument("--stop-on-critical", action="store_true")
    p.add_argument("--name")
    _alert_args(p)
    p.add_argument("--save", action="store_true")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("traffic", help="generate synthetic traffic / a production request log")
    p.add_argument("--n", type=int, default=5000)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--with-prod", action="store_true", help="also log production's responses")
    p.add_argument("--prod", default="prod-v1.4")
    p.add_argument("--out")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("experiments", help="list saved experiments")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("show", help="show a saved experiment")
    p.add_argument("id")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("calibrate", help="false-alarm and power study of the sequential tests")
    p.add_argument("--from-aa", help="measure A/A discordance on this saved experiment")
    p.add_argument("--from-regression", help="measure the regression on this saved experiment")
    p.add_argument("--replicates", type=int, default=1000)
    p.add_argument("--pairs", type=int, default=5000)
    p.add_argument("--alpha", type=float, default=0.02)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--save", action="store_true")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("selftest", help="check every guarantee against planted truth")
    p.add_argument("--quick", action="store_true", help="40k requests instead of 100k")
    p.add_argument("--save", action="store_true", help="also save its experiments for the UI")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("proxy", help="serve the live shadow proxy")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8010)
    p.add_argument("--candidate", default="cand-v1.5")
    p.add_argument("--prod", default="prod-v1.4")
    p.add_argument("--rate", type=float, default=0.05)
    p.add_argument("--salt", default="shadow-1")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--max-inflight", type=int, default=32)
    _judge_args(p)
    _alert_args(p)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # Logs (including alert log lines) go to stderr so --json output stays parseable.
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    if args.command == "info":
        _print(PROJECT.model_dump(mode="json"))
        return 0
    handlers = {
        "versions": cmd_versions,
        "simulate": cmd_simulate,
        "run": cmd_simulate,
        "traffic": cmd_traffic,
        "experiments": cmd_experiments,
        "show": cmd_show,
        "calibrate": cmd_calibrate,
        "selftest": cmd_selftest,
        "proxy": cmd_proxy,
    }
    try:
        return handlers[args.command](args)
    except (ExperimentError, ExecutionError, VersionError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
