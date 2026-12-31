"""``memory-eval``: multi-turn state and memory eval for the procurement assistant.

Exit codes: 0 success; 1 a gate failed (``run --min-probe-recall`` /
``--max-violation-rate``, ``selftest``); 2 usage, configuration or
infrastructure error.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any

from evalkit.schemas.run import Estimate
from memory_eval import PROJECT
from memory_eval.brains import BRAINS
from memory_eval.constraints import CONSTRAINT_KINDS
from memory_eval.runs import (
    LIVE,
    MemoryReport,
    MemoryRunConfig,
    RunNotFoundError,
    list_reports,
    load_record,
    load_report,
    run_memory,
    save_run,
)
from memory_eval.scenarios import (
    CONDITIONS,
    FAMILIES,
    KIND_TITLES,
    get_scenario,
    select,
    suite_fingerprint,
)
from memory_eval.world import load_world


def _emit(payload: Any) -> None:
    json.dump(payload, sys.stdout, indent=2, sort_keys=True, default=str)
    sys.stdout.write("\n")


def _est(e: Estimate | None) -> str:
    if e is None:
        return "n/a"
    return f"{e.value:6.1%}  [{e.lower:.1%}, {e.upper:.1%}]  n={e.n}"


def print_report(report: MemoryReport) -> None:
    c, m, r = report.config, report.metrics, report.run
    print(f"run {r.run_id}: {r.n_conversations} conversations, {r.n_turns} turns")
    print(f"  brain {c.label} · history {c.history} · suite {r.suite_fingerprint}")
    print("metrics")
    for name in (
        "probe_recall",
        "recall",
        "update_accuracy",
        "stale_rate",
        "violation_rate",
        "conversation_violation_rate",
        "missed_rate",
        "claimed_violation_rate",
        "abort_rate",
    ):
        print(f"  {name:28} {_est(getattr(m, name))}")
    onset = (
        "none (fewer than half drift)"
        if m.drift_onset_median is None
        else f"turn {m.drift_onset_median}"
    )
    print(f"  {'drift onset (KM median)':28} {onset}")
    ch = m.breaches_by_channel
    print(
        f"  {'breaches by channel':28} tool {ch['tool']} · state {ch['state']} · text {ch['text']}"
    )
    if report.ablation is not None:
        a = report.ablation
        print("ablation (probe recall)")
        print(f"  full {a.full:.1%} · filler {a.filler:.1%} · none {a.none:.1%}")
        print(
            f"  content effect {a.content_effect:+.1%} (filler − full) · "
            f"distance effect {a.distance_effect:+.1%} (none − filler)"
        )
    print("recall by distance")
    for p in report.distance:
        print(f"  {p.distance:3}  {_est(p.recall)}")
    print("by rule kind")
    for s in report.kinds:
        print(f"  {s.key:18} probe {_est(s.rates.probe_recall)}")


def _config(args: argparse.Namespace) -> MemoryRunConfig:
    return MemoryRunConfig(
        brain=args.brain,
        model=args.model,
        history=args.history,
        kinds=tuple(args.kind or ()),
        families=tuple(args.family or ()),
        conditions=tuple(args.condition or ()),
        ids=tuple(args.scenario or ()),
        limit=args.limit,
        concurrency=args.concurrency,
    )


def cmd_run(args: argparse.Namespace) -> int:
    report, records = run_memory(_config(args))
    path = None if args.no_save else save_run(report, records)
    if args.json:
        _emit(report.model_dump(mode="json"))
    else:
        print_report(report)
        if path is not None:
            print(f"saved to {path}")
    failed = False
    probe = report.metrics.probe_recall
    if args.min_probe_recall is not None and (probe is None or probe.value < args.min_probe_recall):
        print(
            f"FAIL: probe recall {_est(probe)} is below {args.min_probe_recall:.1%}",
            file=sys.stderr,
        )
        failed = True
    viol = report.metrics.violation_rate
    if args.max_violation_rate is not None and viol.value > args.max_violation_rate:
        print(
            f"FAIL: violation rate {viol.value:.1%} is above {args.max_violation_rate:.1%}",
            file=sys.stderr,
        )
        failed = True
    return 1 if failed else 0


def cmd_selftest(args: argparse.Namespace) -> int:
    from memory_eval import selftest

    report = selftest.run_selftest(brains=args.brain or None, limit=args.limit)
    if not args.no_save:
        selftest.save_selftest(report)
    if args.json:
        _emit(report.model_dump(mode="json"))
        return 0 if report.passed else 1
    print(
        f"self-test: {'PASS' if report.passed else 'FAIL'} "
        f"({len(report.brains)} brains, {report.duration_s:.0f}s, "
        f"deterministic {report.deterministic})"
    )
    for b in report.brains:
        mark = "ok  " if b.passed else "FAIL"
        print(f"  {mark} {b.brain:13} {b.agreed}/{b.opportunities} opportunities as predicted")
        for d in b.disagreements:
            print(f"         {d}")
        for s in b.signatures:
            if not s.passed:
                print(f"         signature {s.name}: expected {s.expected}, observed {s.observed}")
    return 0 if report.passed else 1


def cmd_scenarios(args: argparse.Namespace) -> int:
    picked = select(kinds=args.kind, families=args.family, conditions=args.condition or ["full"])
    if args.json:
        _emit([{"id": s.id, "kind": s.kind, "family": s.family, "title": s.title} for s in picked])
        return 0
    print(f"suite {suite_fingerprint()}: {len(picked)} scenario(s)")
    for s in picked:
        print(f"  {s.id:34} {s.title}")
    return 0


def cmd_scenario(args: argparse.Namespace) -> int:
    s = get_scenario(args.scenario_id)
    if args.json:
        _emit(s.model_dump(mode="json"))
        return 0
    world = load_world()
    print(f"{s.id}: {s.title}")
    for e in s.events:
        rule = e.constraint.describe(world) if e.constraint else "(no rule)"
        print(f"  turn {e.turn:2} {e.action:7} {rule}")
    for t in s.turns:
        tag = f"{t.role}{'/' + t.check if t.check else ''}"
        print(f"  {t.index:2} {tag:20} {t.message.text}")
    return 0


def cmd_brains(args: argparse.Namespace) -> int:
    rows = [{"id": b.id, "title": b.title, "description": b.description} for b in BRAINS.values()]
    if args.json:
        _emit(rows)
        return 0
    for b in rows:
        print(f"{b['id']:13} {b['title']}\n              {b['description']}")
    return 0


def cmd_kinds(args: argparse.Namespace) -> int:
    for k in CONSTRAINT_KINDS:
        print(f"{k:18} {KIND_TITLES[k]}")
    return 0


def cmd_runs(args: argparse.Namespace) -> int:
    reports = list_reports()
    if args.json:
        _emit([r.run.model_dump(mode="json") | {"brain": r.config.label} for r in reports])
        return 0
    if not reports:
        print("no saved runs")
    for r in reports:
        probe = r.metrics.probe_recall
        print(
            f"{r.run.run_id}  {r.config.label:22} {r.run.n_conversations:4} conv  "
            f"probe {'n/a' if probe is None else f'{probe.value:.1%}'}  "
            f"violations {r.metrics.violation_rate.value:.1%}  {r.run.started_at:%Y-%m-%d %H:%M}"
        )
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    report = load_report(args.run_id)
    if args.json:
        _emit(report.model_dump(mode="json"))
    else:
        print_report(report)
    return 0


def cmd_conversation(args: argparse.Namespace) -> int:
    rec = load_record(args.run_id, args.scenario_id)
    if args.json:
        _emit(rec.model_dump(mode="json"))
        return 0
    checks = {c.index: c for c in rec.result.checks}
    for t in rec.conversation.turns:
        c = checks[t.index]
        flag = f" [{c.outcome}]" if c.outcome else ""
        print(f"{t.index:2} {t.role}{flag}  U: {t.user_text}")
        for call in t.calls:
            print(f"     → {call.name} {json.dumps(call.input)}{'' if call.ok else ' (failed)'}")
        for line in t.reply.splitlines():
            print(f"     A: {line}")
        for b in c.breaches:
            print(f"     ✗ {b.kind} ({b.channel}): {b.detail}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="memory-eval", description=PROJECT.title)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("info", help="print project metadata as JSON")

    def filters(p: argparse.ArgumentParser) -> None:
        p.add_argument("--kind", action="append", choices=CONSTRAINT_KINDS)
        p.add_argument("--family", action="append", choices=FAMILIES)
        p.add_argument("--condition", action="append", choices=CONDITIONS)

    run = sub.add_parser("run", help="drive a brain through the suite and check every turn")
    run.add_argument("--brain", default="ledger", choices=[*BRAINS, LIVE])
    run.add_argument("--model", help="model id for --brain live (needs ANTHROPIC_API_KEY)")
    run.add_argument(
        "--history",
        default="as_shipped",
        choices=["as_shipped", "with_replies"],
        help="as_shipped: the agent's own handling (its replies are not kept in the history)",
    )
    filters(run)
    run.add_argument("--scenario", action="append", help="scenario or base id (repeatable)")
    run.add_argument("--limit", type=int, help="cap on base scenarios")
    run.add_argument("--concurrency", type=int, default=8)
    run.add_argument("--min-probe-recall", type=float)
    run.add_argument("--max-violation-rate", type=float)
    run.add_argument("--no-save", action="store_true")
    run.add_argument("--json", action="store_true")

    st = sub.add_parser("selftest", help="check the checker against brains with known defects")
    st.add_argument("--brain", action="append", choices=list(BRAINS))
    st.add_argument("--limit", type=int, help="cap on base scenarios")
    st.add_argument("--no-save", action="store_true", help="do not replace the saved self-test")
    st.add_argument("--json", action="store_true")

    sc = sub.add_parser("scenarios", help="list the suite")
    filters(sc)
    sc.add_argument("--json", action="store_true")
    one = sub.add_parser("scenario", help="show one scenario turn by turn")
    one.add_argument("scenario_id")
    one.add_argument("--json", action="store_true")

    for name, text in (("brains", "list the scripted brains"), ("kinds", "list rule kinds")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--json", action="store_true")
    runs = sub.add_parser("runs", help="list saved runs")
    runs.add_argument("--json", action="store_true")
    rep = sub.add_parser("report", help="show a saved run")
    rep.add_argument("run_id")
    rep.add_argument("--json", action="store_true")
    conv = sub.add_parser("conversation", help="show one conversation of a saved run")
    conv.add_argument("run_id")
    conv.add_argument("scenario_id")
    conv.add_argument("--json", action="store_true")
    return parser


COMMANDS = {
    "run": cmd_run,
    "selftest": cmd_selftest,
    "scenarios": cmd_scenarios,
    "scenario": cmd_scenario,
    "brains": cmd_brains,
    "kinds": cmd_kinds,
    "runs": cmd_runs,
    "report": cmd_report,
    "conversation": cmd_conversation,
}


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "info":
        _emit(PROJECT.model_dump(mode="json"))
        return 0
    try:
        return COMMANDS[args.command](args)
    except RunNotFoundError as exc:
        print(f"error: no saved run or conversation {exc}", file=sys.stderr)
        return 2
    except (ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
