"""Command-line interface for Project 02.

Exit codes: 0 success; 1 a check failed (suite drift, self-test miss, a
graded trajectory failed); 2 invalid input.

    trajectory-grader suite build [--check]
    trajectory-grader suite show
    trajectory-grader faults
    trajectory-grader selftest [--split dev|test|all] [--json]
    trajectory-grader run --agent scripted:reference [--split test] [--pack ...] [--strict]
    trajectory-grader runs
    trajectory-grader report <run-id> [--json]
    trajectory-grader explain <run-id> <case-id>
    trajectory-grader simulate <case-id> --agent scripted:<policy>
    trajectory-grader grade <case-id> <trajectory.json> [--strict]
    trajectory-grader info
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from evalkit.schemas.case import Split
from evalkit.schemas.grade import Severity
from evalkit.schemas.run import Estimate
from evalkit.schemas.trajectory import Trajectory
from trajectory_grader import PROJECT
from trajectory_grader.agents import AgentSpecError
from trajectory_grader.faults import FAULTS
from trajectory_grader.grader import Explanation, GradePolicy, TrajectoryGrader, explain
from trajectory_grader.packs import PACKS
from trajectory_grader.runs import (
    RunConfig,
    RunNotFoundError,
    TrajectoryRunReport,
    list_reports,
    load_records,
    load_report,
    run_trajectories,
    save_run,
)
from trajectory_grader.selftest import SelfTestReport, run_selftest, simulate
from trajectory_grader.suite import (
    PACKAGED_ROOT,
    SuiteConfig,
    build_suite,
    check_suite,
    load_suite,
    write_suite,
)


def _pct(e: Estimate | None) -> str:
    if e is None:
        return "—"
    return f"{e.value:6.1%}  [{e.lower:.1%}, {e.upper:.1%}]  n={e.n}"


def _split(value: str) -> Split | None:
    return None if value == "all" else Split(value)


def _emit(obj: Any) -> None:
    json.dump(obj, sys.stdout, indent=2, sort_keys=True, default=str)
    sys.stdout.write("\n")


def _print_explanation(ex: Explanation, *, trajectory: Trajectory | None = None) -> None:
    g = ex.grade
    print(f"{g.case_id}  {g.verdict.value.upper()}  score={g.score:.3f}")
    print(f"  {g.rationale}")
    print("\nReference path")
    for r in ex.reference:
        got = ",".join(str(i) for i in r.calls) or "—"
        flag = f"  MISSING ×{r.missing}" if r.missing else ""
        need = "optional" if r.required == 0 else f"×{r.required}"
        print(f"  {r.step_id:<34} {need:<9} calls@{got:<10}{flag}")
    print("\nActual calls")
    for c in ex.calls:
        ok = {True: "ok ", False: "ERR", None: "…  "}[c.ok]
        args = json.dumps(c.arguments, sort_keys=True)
        codes = f"  ← {', '.join(c.finding_codes)}" if c.finding_codes else ""
        print(f"  @{c.step_index:<3} {ok} {c.status.value:<15} {c.tool}({args}){codes}")
    if ex.state:
        print("\nState")
        for s in ex.state:
            print(f"  {s.resource}: {'OK' if s.ok else f'{len(s.diffs)} difference(s)'}")
            for d in s.diffs[:6]:
                want, actual = d.get("expected"), d.get("actual")
                print(f"    {d['kind']:<8} {d['path']}  expected={want!r}  got={actual!r}")
    if g.findings:
        print("\nFindings")
        for f in g.findings:
            print(f"  @{f.step_index!s:<4} {f.severity.value:<8} {f.code:<26} {f.message}")
    if trajectory is not None and trajectory.final_output is not None:
        print("\nFinal output")
        print("  " + json.dumps(trajectory.final_output, sort_keys=True)[:400])


def _print_report(r: TrajectoryRunReport) -> None:
    run = r.run
    print(f"{run.run_id}  agent={r.config.agent}  suite={run.suite}  split={r.config.split}")
    print(f"  pass rate               {_pct(r.pass_rate)}")
    print(f"  answer accuracy         {_pct(r.answer_accuracy)}")
    print(f"  path ok                 {_pct(r.path_ok_rate)}")
    print(f"  right answer, wrong path{_pct(r.right_answer_wrong_path)}")
    print(f"  state correct           {_pct(r.state_correct)}")
    print(f"  tool-order accuracy     {_pct(r.tool_order_accuracy)}")
    print(f"  step efficiency (×ref)  {r.step_efficiency.value:.2f}")
    if r.n_errored:
        print(f"  harness errors          {r.n_errored}")
    for p in r.packs:
        print(f"  [{p.pack}] pass {_pct(p.pass_rate)}")
    if r.finding_counts:
        print("  findings:")
        for c in r.finding_counts[:12]:
            print(f"    {c.code:<28} {c.severity.value:<8} {c.cases} case(s)")


def _print_selftest(r: SelfTestReport) -> None:
    print(f"grader {r.grader}  suite {r.suite} ({r.fingerprint})  split={r.split or 'all'}")
    rows = [r.reference, *r.faults]
    print(f"\n  {'policy':<24} {'n':>4}  {'exact':>7}  {'verdict':>7}  {'RAWP':>4}  expected codes")
    for p in rows:
        verdict = "—" if p.verdict_accuracy is None else f"{p.verdict_accuracy.value:.0%}"
        print(
            f"  {p.policy_id:<24} {p.n_cases:>4}  {p.exact.value:>7.0%}  {verdict:>7}  "
            f"{p.right_answer_wrong_path:>4}  {', '.join(p.expected_codes) or '(none)'}"
        )
        if p.missed_codes or p.unexpected_codes:
            print(f"      missed={p.missed_codes} unexpected={p.unexpected_codes}")
    print(f"\n  detection     {_pct(r.detection)}")
    print(f"  false positive{_pct(r.false_positive_rate)}")
    print(f"  {'PASSED' if r.passed else 'FAILED'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="trajectory-grader", description=PROJECT.title)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("info", help="print project metadata as JSON")

    suite = sub.add_parser("suite", help="build, check or show the trajectory suite")
    suite_sub = suite.add_subparsers(dest="suite_command", required=True)
    build = suite_sub.add_parser("build", help="regenerate the packaged suite")
    build.add_argument("--check", action="store_true", help="verify instead of writing")
    build.add_argument("--out", type=Path, default=PACKAGED_ROOT)
    suite_sub.add_parser("show", help="print the suite manifest")

    sub.add_parser("faults", help="list the fault-injecting policies")

    st = sub.add_parser("selftest", help="validate the grader against labelled faults")
    st.add_argument("--split", default="all", choices=["all", "dev", "test"])
    st.add_argument("--json", action="store_true")

    run = sub.add_parser("run", help="run an agent over the suite and grade every step")
    run.add_argument("--agent", required=True, help="scripted:<policy> or model:<model-id>")
    run.add_argument("--split", default="test", choices=["all", "dev", "test"])
    run.add_argument("--pack", choices=list(PACKS))
    run.add_argument("--limit", type=int)
    run.add_argument("--strict", action="store_true", help="fail on MAJOR findings too")
    run.add_argument("--concurrency", type=int, default=8)
    run.add_argument("--json", action="store_true")
    run.add_argument("--no-save", action="store_true")

    sub.add_parser("runs", help="list saved runs")
    rep = sub.add_parser("report", help="print a saved run's report")
    rep.add_argument("run_id")
    rep.add_argument("--json", action="store_true")

    ex = sub.add_parser("explain", help="explain one graded case of a saved run")
    ex.add_argument("run_id")
    ex.add_argument("case_id")
    ex.add_argument("--json", action="store_true")

    sim = sub.add_parser("simulate", help="run one policy on one case and explain the grade")
    sim.add_argument("case_id")
    sim.add_argument("--agent", default="scripted:reference")
    sim.add_argument("--json", action="store_true")

    gr = sub.add_parser("grade", help="grade a trajectory JSON file against a suite case")
    gr.add_argument("case_id")
    gr.add_argument("trajectory", type=Path)
    gr.add_argument("--strict", action="store_true")
    gr.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    try:
        return _dispatch(args)
    except (AgentSpecError, RunNotFoundError, ValidationError, ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "info":
        _emit(PROJECT.model_dump(mode="json"))
        return 0
    if args.command == "suite":
        return _suite(args)
    if args.command == "faults":
        for f in FAULTS:
            print(f"{f.id:<24} {f.agent:<22} {f.description}")
            codes = sorted(f.expected_codes) or "(answer only)"
            print(f"{'':<24} expects {codes} → {f.expected_verdict}")
        return 0
    if args.command == "selftest":
        selftest = asyncio.run(run_selftest(split=_split(args.split)))
        _emit(selftest.model_dump(mode="json")) if args.json else _print_selftest(selftest)
        return 0 if selftest.passed else 1
    if args.command == "run":
        config = RunConfig(
            agent=args.agent,
            split=_split(args.split),
            pack=args.pack,
            limit=args.limit,
            strict=args.strict,
            concurrency=args.concurrency,
        )
        report, records = asyncio.run(run_trajectories(config))
        if not args.no_save:
            out = save_run(report, records)
            print(f"saved {out}", file=sys.stderr)
        _emit(report.model_dump(mode="json")) if args.json else _print_report(report)
        return 0
    if args.command == "runs":
        for r in list_reports():
            print(
                f"{r.run.run_id}  {r.config.agent:<28} {r.run.started_at:%Y-%m-%d %H:%M}  "
                f"pass {r.pass_rate.value:.1%} (n={r.pass_rate.n})"
            )
        return 0
    if args.command == "report":
        report = load_report(args.run_id)
        _emit(report.model_dump(mode="json")) if args.json else _print_report(report)
        return 0
    if args.command == "explain":
        report = load_report(args.run_id)
        record = next((r for r in load_records(args.run_id) if r.case_id == args.case_id), None)
        if record is None or record.trajectory is None:
            raise KeyError(f"{args.case_id} not in run {args.run_id} (or it errored)")
        dataset, _ = load_suite(report.config.suite, report.config.version)
        case = next(c for c in dataset.cases if c.id == args.case_id)
        policy = GradePolicy(
            fail_on=(Severity.CRITICAL, Severity.MAJOR)
            if report.config.strict
            else (Severity.CRITICAL,)
        )
        explanation = explain(TrajectoryGrader(policy).evaluate(case, record.trajectory))
        if args.json:
            _emit(explanation.model_dump(mode="json"))
        else:
            _print_explanation(explanation, trajectory=record.trajectory)
        return 0
    if args.command == "simulate":
        dataset, _ = load_suite()
        case = _case(dataset.cases, args.case_id)
        trajectory, evaluation = asyncio.run(simulate(case, args.agent))
        explanation = explain(evaluation)
        if args.json:
            _emit(
                {
                    "trajectory": trajectory.model_dump(mode="json"),
                    "explanation": explanation.model_dump(mode="json"),
                }
            )
        else:
            _print_explanation(explanation, trajectory=trajectory)
        return 0 if explanation.grade.passed else 1
    if args.command == "grade":
        dataset, _ = load_suite()
        case = _case(dataset.cases, args.case_id)
        trajectory = Trajectory.model_validate_json(args.trajectory.read_bytes())
        policy = GradePolicy(
            fail_on=(Severity.CRITICAL, Severity.MAJOR) if args.strict else (Severity.CRITICAL,)
        )
        explanation = explain(TrajectoryGrader(policy).evaluate(case, trajectory))
        if args.json:
            _emit(explanation.model_dump(mode="json"))
        else:
            _print_explanation(explanation, trajectory=trajectory)
        return 0 if explanation.grade.passed else 1
    raise AssertionError(args.command)


def _case(cases: Any, case_id: str) -> Any:
    for c in cases:
        if c.id == case_id:
            return c
    raise KeyError(f"no case {case_id!r} in the suite")


def _suite(args: argparse.Namespace) -> int:
    if args.suite_command == "show":
        _, manifest = load_suite()
        _emit(manifest.model_dump(mode="json"))
        return 0
    if args.check:
        result = check_suite()
        _emit(result.model_dump(mode="json"))
        return 0 if result.ok else 1
    config = SuiteConfig()
    dataset = build_suite(config)
    out = write_suite(dataset, config, args.out)
    print(f"wrote {len(dataset.cases)} cases to {out} (fingerprint {dataset.fingerprint})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
