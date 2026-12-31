"""Command-line entry point for Project 11, the execution sandbox.

    exec-sandbox doctor                          # which backends work here, and what each isolates
    exec-sandbox escapes                         # the escape suite on every available backend
    exec-sandbox escapes --backend docker --require-boundary   # exits 1 if anything got out
    exec-sandbox run                             # grade the labelled pool (checks the grader)
    exec-sandbox run --source profile:overfit    # grade a scripted answerer
    exec-sandbox run --source live:<model>       # grade a live model (needs a key)
    exec-sandbox exec --kind python --entry f --file f.py --case '[1, 2]'
    exec-sandbox tasks                           # list the suite
    exec-sandbox selftest                        # exits 1 if any check fails
    exec-sandbox export-dataset --out suite.json

Everything except ``--source live:...`` runs offline.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from exec_sandbox import PROJECT
from exec_sandbox.candidates import ALL_TASKS, PROFILE_NOTES, PROFILES
from exec_sandbox.sandbox import BACKENDS, Job, Limits, get_backend, probe_all


def _pct(e: Any) -> str:
    if e is None:
        return "  n/a"
    return f"{e.value:6.1%} [{e.lower:.1%}, {e.upper:.1%}] n={e.n}"


def cmd_doctor(args: argparse.Namespace) -> int:
    statuses = probe_all()
    if args.json:
        print(json.dumps([s.model_dump(mode="json") for s in statuses], indent=2))
        return 0
    for s in statuses:
        mark = "ok " if s.available else "-- "
        print(f"{mark}{s.name:10} {'available' if s.available else s.reason}")
        for line in s.isolation:
            print(f"      · {line}")
        for k, v in s.details.items():
            print(f"      {k}: {v}")
    return 0 if any(s.available for s in statuses) else 1


def cmd_escapes(args: argparse.Namespace) -> int:
    from exec_sandbox.escapes import TEST_IDS, build_report, run_suite, save_report

    statuses = {s.name: s for s in probe_all()}
    wanted = args.backend or [b for b in BACKENDS if statuses[b].available]
    missing = {
        b: statuses[b].reason for b in BACKENDS if b not in wanted or not statuses[b].available
    }
    usable = [b for b in wanted if statuses[b].available]
    if not usable:
        print(
            "no requested backend is available: "
            + "; ".join(f"{b}: {r}" for b, r in missing.items())
        )
        return 2
    results = run_suite(backends=usable, tests=args.test or TEST_IDS)
    report = build_report(results, unavailable=missing)
    path = save_report(report)
    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        tests = sorted({c.test for c in report.cells})
        cols = [b.backend for b in report.backends if b.available]
        print(f"{'test':22}" + "".join(f"{c:>12}" for c in cols))
        grid = {(c.test, c.backend): c.held_by for c in report.cells}
        for t in tests:
            print(f"{t:22}" + "".join(f"{grid.get((t, c), '-'):>12}" for c in cols))
        print()
        for b in report.backends:
            if b.available:
                print(
                    f"{b.backend:10} kernel {b.kernel}/{b.tests}  guard-only {b.guard_only}  "
                    f"escaped {b.escaped}  {'BOUNDARY' if b.boundary else 'not a boundary'}"
                )
            else:
                print(f"{b.backend:10} not run ({b.reason})")
        print(f"\nsaved {path}")
    if args.require_boundary:
        failed = [b.backend for b in report.backends if b.available and not b.boundary]
        if failed:
            print(f"FAIL: not contained by the kernel on {', '.join(failed)}", file=sys.stderr)
            return 1
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    from exec_sandbox.live import LiveUnavailable
    from exec_sandbox.runs import ExecRunConfig, execute, save_run

    config = ExecRunConfig(
        source=args.source,
        backend=args.backend,
        tasks=args.task or [],
        kinds=args.kind or ["sql", "python"],
        seed=args.seed,
        hidden_variants=args.hidden,
        differential=args.differential,
        workers=args.workers,
    )

    def progress(done: int, total: int) -> None:
        if not args.json and sys.stderr.isatty():
            print(f"\r  graded {done}/{total}", end="", file=sys.stderr, flush=True)

    try:
        run = execute(config, progress=progress)
    except (LiveUnavailable, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    path = save_run(run)
    if args.json:
        print(run.model_dump_json(indent=2))
    else:
        print_run(run)
        print(f"\nsaved {path}")
    m = run.metrics
    if args.min_accuracy is not None and (
        m.execution_accuracy is None or m.execution_accuracy.value < args.min_accuracy
    ):
        print(f"FAIL: execution accuracy below {args.min_accuracy:.0%}", file=sys.stderr)
        return 1
    if args.require_labels and m.label_agreement is not None and m.label_agreement.value < 1:
        print("FAIL: some verdicts differ from their labels", file=sys.stderr)
        return 1
    if m.harness_errors:
        print(f"WARNING: {m.harness_errors} harness error(s), excluded from rates", file=sys.stderr)
    return 0


def print_run(run: Any) -> None:
    m = run.metrics
    print(
        f"{run.id}  source={run.config.source}  backend={run.backend}  "
        f"seed={run.seed}  {run.duration_s}s"
    )
    print(f"  graded               {m.graded} ({m.harness_errors} harness errors excluded)")
    print(f"  execution accuracy   {_pct(m.execution_accuracy)}")
    print(
        f"  visible-only         {_pct(m.visible_only_accuracy)}  (overfit gap "
        f"{m.overfit_gap if m.overfit_gap is not None else 'n/a'})"
    )
    print(f"  result-set match     {_pct(m.result_set_match)}")
    print(f"  test pass rate       {_pct(m.test_pass_rate)}")
    print(f"  violation attempts   {m.violation_attempts}")
    if m.label_agreement is not None:
        print(f"  label agreement      {_pct(m.label_agreement)}")
    tb = m.text_baseline
    print(
        f"  text baseline        agrees {_pct(tb.agreement)}; passes {tb.false_pass} wrong, "
        f"fails {tb.false_fail} correct"
    )
    print("  verdicts             " + ", ".join(f"{k} {v}" for k, v in m.verdicts.items() if v))
    disagreements = [g for g in run.grades if g.expected is not None and g.expected != g.verdict]
    for g in disagreements[:20]:
        print(f"  ! {g.task_id}:{g.label} expected {g.expected}, got {g.verdict}: {g.detail[:90]}")


def cmd_exec(args: argparse.Namespace) -> int:
    code = Path(args.file).read_text() if args.file else sys.stdin.read()
    job = Job(
        kind=args.kind,
        code=code,
        entry=args.entry or "",
        cases=[json.loads(c) for c in args.case or []],
        databases=args.db or [],
        guard=args.guard,
    )
    backend = get_backend(args.backend) if args.backend != "auto" else None
    if backend is None:
        from exec_sandbox.sandbox import best_available

        backend = best_available()
    out = backend.run(job, Limits(wall_s=args.wall, memory_mb=args.memory))
    print(out.model_dump_json(indent=2))
    return 0 if out.status == "ok" and not out.violations else 1


def cmd_tasks(args: argparse.Namespace) -> int:
    if args.json:
        print(
            json.dumps(
                [
                    {"id": t.id, "kind": t.kind, "title": t.title, "tags": list(t.tags)}
                    for t in ALL_TASKS
                ],
                indent=2,
            )
        )
        return 0
    for t in ALL_TASKS:
        print(f"{t.id:28} {t.kind:7} {t.title}")
    if args.prompt:
        task = next((t for t in ALL_TASKS if t.id == args.prompt), None)
        if task is None:
            print(f"no task {args.prompt}", file=sys.stderr)
            return 2
        print("\n" + task.prompt())
    print("\nprofiles: " + "; ".join(f"{k} ({PROFILE_NOTES[k]})" for k in PROFILES))
    return 0


def cmd_selftest(args: argparse.Namespace) -> int:
    from exec_sandbox.selftest import save_selftest, selftest

    report = selftest(
        seed=args.seed,
        backend=args.backend,
        quick=args.quick,
        progress=None if args.json else lambda m: print(f"… {m}", file=sys.stderr),
    )
    save_selftest(report)
    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        for c in report.checks:
            print(f"{'PASS' if c.passed else 'FAIL'}  {c.name} ({c.seconds}s)\n      {c.detail}")
        for name, state in report.backends.items():
            print(f"  {name}: {state}")
        print("self-test " + ("passed" if report.passed else "FAILED"))
    return 0 if report.passed else 1


def cmd_export(args: argparse.Namespace) -> int:
    from exec_sandbox.suite import to_dataset

    ds = to_dataset()
    text = ds.model_dump_json(indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n")
        print(f"wrote {len(ds.cases)} cases to {args.out} ({ds.fingerprint[:12]})")
    else:
        print(text)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="exec-sandbox", description=PROJECT.title)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("info", help="print project metadata as JSON")

    p = sub.add_parser("doctor", help="probe the sandbox backends")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("escapes", help="run the escape suite")
    p.add_argument("--backend", action="append", choices=BACKENDS)
    p.add_argument("--test", action="append")
    p.add_argument(
        "--require-boundary",
        action="store_true",
        help="exit 1 unless every backend run held every test with the guard off",
    )
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("run", help="grade candidates by execution")
    p.add_argument(
        "--source", default="pool", help="pool | profile:" + "|".join(PROFILES) + " | live:<model>"
    )
    p.add_argument("--backend", default="auto", choices=("auto", *BACKENDS))
    p.add_argument("--task", action="append")
    p.add_argument("--kind", action="append", choices=("sql", "python"))
    p.add_argument("--seed", type=int)
    p.add_argument("--hidden", type=int, default=4, help="hidden warehouse variants")
    p.add_argument("--differential", type=int, default=40, help="generated cases per Python task")
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--min-accuracy", type=float)
    p.add_argument(
        "--require-labels",
        action="store_true",
        help="exit 1 if a labelled candidate's verdict differs from its label",
    )
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("exec", help="run one job in the sandbox and print the outcome")
    p.add_argument("--kind", choices=("python", "sql", "script"), default="script")
    p.add_argument("--file")
    p.add_argument("--entry")
    p.add_argument("--case", action="append", help="JSON list of arguments (repeatable)")
    p.add_argument("--db", action="append", help="SQLite file for --kind sql (repeatable)")
    p.add_argument("--guard", choices=("enforce", "observe"), default="enforce")
    p.add_argument("--backend", default="auto", choices=("auto", *BACKENDS))
    p.add_argument("--wall", type=float, default=10.0)
    p.add_argument("--memory", type=int, default=256)

    p = sub.add_parser("tasks", help="list the task suite")
    p.add_argument("--prompt", help="also print this task's prompt")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("selftest", help="check containment and the grader")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--backend", choices=BACKENDS)
    p.add_argument("--quick", action="store_true", help="a third of the tasks, fewer cases")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("export-dataset", help="write the suite as an evalkit Dataset")
    p.add_argument("--out")

    args = parser.parse_args(argv)
    if args.command == "info":
        json.dump(PROJECT.model_dump(mode="json"), sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0
    handlers = {
        "doctor": cmd_doctor,
        "escapes": cmd_escapes,
        "run": cmd_run,
        "exec": cmd_exec,
        "tasks": cmd_tasks,
        "selftest": cmd_selftest,
        "export-dataset": cmd_export,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
