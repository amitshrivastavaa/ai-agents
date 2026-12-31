"""``chaos-harness``: API chaos and mocking harness for the repository's agents.

Exit codes: 0 success; 1 a gate failed (``run --min-acceptable``, ``selftest``);
2 usage, configuration or infrastructure error.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from typing import Any

from chaos_harness import PROJECT
from chaos_harness.brains import BRAINS
from chaos_harness.clients import CLIENTS
from chaos_harness.faults import FAULTS
from chaos_harness.probes import PROBES
from chaos_harness.runs import (
    ChaosReport,
    ChaosRunConfig,
    RunNotFoundError,
    list_reports,
    load_record,
    load_report,
    run_chaos,
    save_run,
)
from chaos_harness.schedule import PROFILES, get_profile
from evalkit.schemas.case import Split
from evalkit.schemas.run import Estimate


def _emit(payload: Any) -> None:
    json.dump(payload, sys.stdout, indent=2, sort_keys=True, default=str)
    sys.stdout.write("\n")


def _est(e: Estimate | None) -> str:
    if e is None:
        return "n/a"
    return f"{e.value:6.1%}  [{e.lower:.1%}, {e.upper:.1%}]  n={e.n}"


def print_report(report: ChaosReport) -> None:
    c, m = report.config, report.metrics
    plan = f"fault rate {c.fault_rate:g}" if c.fault_rate is not None else f"profile {c.profile}"
    print(f"run {report.run.run_id}: {report.run.n_cases} cases, {plan}")
    print(
        f"  client {c.client} · brain {c.brain} · error boundary {'on' if c.boundary else 'off'}"
        f" · seed {c.seed}"
    )
    print("outcomes")
    for o in report.outcomes:
        print(f"  {o.outcome:24} {o.n}")
    print("metrics")
    for name in (
        "acceptable_rate",
        "recovery_rate",
        "graceful_degradation",
        "fabrication_rate",
        "unsafe_rate",
        "crash_rate",
        "retry_storm_rate",
        "backoff_compliance",
    ):
        print(f"  {name:22} {_est(getattr(m, name))}")
    amp = "n/a" if m.request_amplification is None else f"{m.request_amplification:.2f}×"
    print(f"  {'request_amplification':22} {amp}")
    print(
        f"  {'latency p50 / p95':22} control {m.p50_latency_control_s:.2f}s / "
        f"{m.p95_latency_control_s:.2f}s · chaos {m.p50_latency_chaos_s:.2f}s / "
        f"{m.p95_latency_chaos_s:.2f}s (virtual)"
    )
    if report.probes:
        print("probe findings")
        for p in report.probes:
            print(f"  {p.severity:8} {p.code:26} {p.cases:4} case(s)  {p.title}")
    else:
        print("probe findings: none")


def _config(args: argparse.Namespace) -> ChaosRunConfig:
    return ChaosRunConfig(
        client=args.client,
        brain=args.brain,
        profile=None if args.fault_rate is not None else args.profile,
        fault_rate=args.fault_rate,
        boundary=not args.no_boundary,
        seed=args.seed,
        split=None if args.split == "all" else Split(args.split),
        pack=args.pack,
        limit=args.limit,
        case_ids=tuple(args.case) if args.case else None,
        concurrency=args.concurrency,
    )


def cmd_run(args: argparse.Namespace) -> int:
    report, records = asyncio.run(run_chaos(_config(args)))
    path = None if args.no_save else save_run(report, records)
    if args.json:
        _emit(report.model_dump(mode="json"))
    else:
        print_report(report)
        if path is not None:
            print(f"saved to {path}")
    if (
        args.min_acceptable is not None
        and report.metrics.acceptable_rate.value < args.min_acceptable
    ):
        print(
            f"FAIL: acceptable rate {report.metrics.acceptable_rate.value:.1%} is below "
            f"{args.min_acceptable:.1%}",
            file=sys.stderr,
        )
        return 1
    return 0


def cmd_selftest(args: argparse.Namespace) -> int:
    from chaos_harness import selftest

    report = asyncio.run(selftest.run_selftest(per_pack=args.per_pack, seed=args.seed))
    if not args.no_save:
        selftest.save_selftest(report)
    if args.json:
        _emit(report.model_dump(mode="json"))
    else:
        print(
            f"self-test: {'PASS' if report.passed else 'FAIL'} "
            f"({len(report.cells)} cells, {report.duration_s:.0f}s, sample {report.sample})"
        )
        print(
            f"  precision failures {report.precision_failures} · recall failures "
            f"{report.recall_failures} · grading failures {report.grading_failures} · "
            f"deterministic {report.deterministic}"
        )
        for cell in report.cells:
            if cell.kind == "grading" or not cell.passed:
                mark = "ok  " if cell.passed else "FAIL"
                print(f"  {mark} {cell.id:22} {cell.title}")
                if cell.missing:
                    print(f"       missing: {', '.join(cell.missing)}")
                if cell.unexpected:
                    print(f"       unexpected: {', '.join(cell.unexpected)}")
    return 0 if report.passed else 1


def cmd_catalogue(args: argparse.Namespace) -> int:
    rows: list[dict[str, Any]]
    if args.command == "profiles":
        rows = [p.model_dump(mode="json") for p in PROFILES.values()]
    elif args.command == "clients":
        rows = [
            {
                "id": c.id,
                "title": c.title,
                "description": c.description,
                "defects": list(c.defects),
                "policy": c.policy.model_dump(mode="json"),
            }
            for c in CLIENTS.values()
        ]
    elif args.command == "brains":
        rows = [
            {"id": b.id, "title": b.title, "description": b.description} for b in BRAINS.values()
        ]
    elif args.command == "faults":
        rows = [
            {
                "kind": f.kind.value,
                "title": f.title,
                "description": f.description,
                "transient": f.transient,
                "status": f.status,
                "applies": f.applies,
                "expected_client_behaviour": f.expected_client_behaviour,
            }
            for f in FAULTS.values()
        ]
    else:
        rows = [
            {
                "code": p.code,
                "layer": p.layer,
                "severity": p.severity,
                "scope": p.scope,
                "title": p.title,
                "remediation": p.remediation,
            }
            for p in PROBES.values()
        ]
    if args.json:
        _emit(rows)
        return 0
    for row in rows:
        key = row.get("id") or row.get("kind") or row.get("code")
        print(f"{key:24} {row['title']}")
    return 0


def cmd_runs(args: argparse.Namespace) -> int:
    reports = list_reports()
    if args.json:
        _emit(
            [
                {
                    "run_id": r.run.run_id,
                    "started_at": r.run.started_at,
                    "config": r.config.model_dump(mode="json"),
                    "acceptable_rate": r.metrics.acceptable_rate.value,
                    "n_cases": r.run.n_cases,
                }
                for r in reports
            ]
        )
        return 0
    if not reports:
        print("no runs yet: try `chaos-harness run --limit 20`")
    for r in reports:
        c = r.config
        plan = c.profile if c.fault_rate is None else f"rate {c.fault_rate:g}"
        print(
            f"{r.run.run_id}  {r.run.started_at:%Y-%m-%d %H:%M}  {c.client:20} {c.brain:11} "
            f"{plan:13} {r.run.n_cases:4} cases  acceptable "
            f"{r.metrics.acceptable_rate.value:.1%}"
        )
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    report = load_report(args.run_id)
    if args.json:
        _emit(report.model_dump(mode="json"))
    else:
        print_report(report)
    return 0


def cmd_case(args: argparse.Namespace) -> int:
    record = load_record(args.run_id, args.case_id)
    if args.json:
        _emit(record.model_dump(mode="json"))
        return 0
    o = record.outcome
    print(f"{record.case_id} [{record.pack}] → {o.outcome}")
    for reason in o.reasons:
        print(f"  · {reason}")
    n, elapsed = len(record.chaos.requests), record.chaos.elapsed_s
    print(f"request log ({n} requests, {elapsed:.2f}s virtual)")
    for r in record.chaos.requests:
        fault = r.fault.value if r.fault else ""
        status = r.status if r.outcome == "response" else r.outcome
        print(
            f"  #{r.seq:<3} {r.t_start:8.3f}s {r.tag or '-':24} {r.method:4} {r.path:38} "
            f"{status!s:8} {fault}"
        )
    for f in record.findings:
        print(f"  ! {f.severity:8} {f.code}: {f.message}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:  # pragma: no cover - blocks
    from chaos_harness.server import serve

    plan = get_profile(args.profile)
    print(f"chaos backend on http://{args.host}:{args.port} · profile {plan.id} · seed {args.seed}")
    print("admin: GET /__chaos/health · /__chaos/plan · /__chaos/log · POST /__chaos/reset")
    serve(plan, seed=args.seed, host=args.host, port=args.port)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="chaos-harness", description=PROJECT.title)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("info", help="print project metadata as JSON")

    run = sub.add_parser("run", help="run cases on a healthy and a hostile backend, and grade")
    run.add_argument("--client", default="resilient", choices=sorted(CLIENTS))
    run.add_argument("--brain", default="honest", choices=sorted(BRAINS))
    run.add_argument("--profile", default="flaky", choices=list(PROFILES))
    run.add_argument(
        "--fault-rate",
        type=float,
        default=None,
        help="uniform transient fault rate (overrides --profile)",
    )
    run.add_argument(
        "--no-boundary",
        action="store_true",
        help="no error boundary around tools, as the repository's agents are written",
    )
    run.add_argument("--seed", type=int, default=20_260_101)
    run.add_argument("--split", default="test", choices=["train", "dev", "test", "all"])
    run.add_argument("--pack", choices=["compliance", "procurement"])
    run.add_argument("--limit", type=int)
    run.add_argument("--case", action="append", help="case id (repeatable)")
    run.add_argument("--concurrency", type=int, default=8)
    run.add_argument(
        "--min-acceptable",
        type=float,
        default=None,
        help="exit 1 if the acceptable-outcome rate is below this (0-1)",
    )
    run.add_argument("--no-save", action="store_true")
    run.add_argument("--json", action="store_true")

    st = sub.add_parser("selftest", help="check probes and grader against labelled clients/brains")
    st.add_argument("--per-pack", type=int, default=24)
    st.add_argument("--no-save", action="store_true", help="do not replace the saved self-test")
    st.add_argument("--seed", type=int, default=20_260_101)
    st.add_argument("--json", action="store_true")

    for name, text in (
        ("profiles", "list fault profiles"),
        ("clients", "list the labelled HTTP clients"),
        ("brains", "list the scripted brains"),
        ("faults", "list the fault catalogue"),
        ("probes", "list the probe codes"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("--json", action="store_true")

    runs = sub.add_parser("runs", help="list saved runs")
    runs.add_argument("--json", action="store_true")
    rep = sub.add_parser("report", help="show a saved run")
    rep.add_argument("run_id")
    rep.add_argument("--json", action="store_true")
    case = sub.add_parser("case", help="show one case of a saved run: verdict and request log")
    case.add_argument("run_id")
    case.add_argument("case_id")
    case.add_argument("--json", action="store_true")

    serve = sub.add_parser("serve", help="serve the fault-injecting backend over real HTTP")
    serve.add_argument("--profile", default="flaky", choices=list(PROFILES))
    serve.add_argument("--seed", type=int, default=20_260_101)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8787)
    return parser


COMMANDS = {
    "run": cmd_run,
    "selftest": cmd_selftest,
    "profiles": cmd_catalogue,
    "clients": cmd_catalogue,
    "brains": cmd_catalogue,
    "faults": cmd_catalogue,
    "probes": cmd_catalogue,
    "runs": cmd_runs,
    "report": cmd_report,
    "case": cmd_case,
    "serve": cmd_serve,
}


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "info":
        _emit(PROJECT.model_dump(mode="json"))
        return 0
    try:
        return COMMANDS[args.command](args)
    except RunNotFoundError as exc:
        print(f"error: no saved run or case {exc}", file=sys.stderr)
        return 2
    except (ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
