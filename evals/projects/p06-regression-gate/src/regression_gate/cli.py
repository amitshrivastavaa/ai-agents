"""``regression-gate``: capture goldens, replay them, and gate a change.

Exit codes: 0 pass, 1 blocked (or a failed check), 2 the gate could not run.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any

from evalkit.schemas.case import Split
from evalkit.sut.repo_agents import AgentsNotFoundError
from regression_gate import PROJECT
from regression_gate.compare import ComparisonError
from regression_gate.gate import (
    EXIT_BLOCK,
    EXIT_ERROR,
    EXIT_PASS,
    CheckNotFoundError,
    evaluate,
    list_checks,
    load_check,
    run_check,
    save_check,
)
from regression_gate.golden import (
    DEFAULT_GOLDEN,
    GoldenIntegrityError,
    capture,
    check_capture,
    golden_dir,
    load_golden,
    write_golden,
)
from regression_gate.mutations import MUTATIONS, get_mutation
from regression_gate.policy import GatePolicy, load_policy
from regression_gate.replay import baseline_from_golden, read_result, replay, write_result
from regression_gate.report import to_junit, to_markdown, to_text
from regression_gate.selftest import run_selftest, save_selftest
from trajectory_grader.agents import AgentSpecError


def _print_json(value: Any) -> None:
    json.dump(value, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")


def _golden_path(args: argparse.Namespace) -> Path:
    return Path(args.golden) if args.golden else golden_dir(DEFAULT_GOLDEN)


def _policy(args: argparse.Namespace) -> GatePolicy:
    policy = load_policy(Path(args.policy) if args.policy else None)
    return policy.with_overrides(
        threshold=getattr(args, "threshold", None),
        strict=True if getattr(args, "strict", False) else None,
    )


# ── golden ────────────────────────────────────────────────────────────────


def _cmd_golden(args: argparse.Namespace) -> int:
    directory = _golden_path(args)
    if args.golden_command == "show":
        store = load_golden(directory)
        _print_json(store.manifest.model_dump(mode="json"))
        return EXIT_PASS
    if args.golden_command == "verify":
        store = load_golden(directory)
        baseline = baseline_from_golden(store)
        approved = {c.case_id: c.verdict for c in store.cases}
        drifted = [o.case_id for o in baseline.outcomes if o.verdict is not approved[o.case_id]]
        result = {
            "ok": not drifted,
            "fingerprint": store.manifest.fingerprint,
            "cases": store.manifest.n_cases,
            "grader_drift": drifted,
        }
        _print_json(result)
        return EXIT_PASS if not drifted else EXIT_BLOCK
    if args.golden_command == "capture":
        if args.check:
            check = asyncio.run(check_capture(directory))
            _print_json(check.model_dump(mode="json"))
            return EXIT_PASS if check.ok else EXIT_BLOCK
        store = asyncio.run(
            capture(
                args.driver,
                name=directory.name,
                split=Split(args.split) if args.split else None,
                pack=args.pack,
                concurrency=args.concurrency,
            )
        )
        out = Path(args.out) if args.out else directory
        write_golden(store, out)
        m = store.manifest
        print(
            f"captured {m.n_cases} goldens from {m.driver} ({m.approved_pass} approved pass) "
            f"→ {out} fingerprint {m.fingerprint}"
        )
        if m.approved_pass < m.n_cases:
            print(
                f"note: {m.n_cases - m.approved_pass} golden(s) fail their own grade; they are "
                "kept as the baseline, so the gate only blocks on *new* failures",
                file=sys.stderr,
            )
        return EXIT_PASS
    raise AssertionError(args.golden_command)


# ── replay / compare / check ──────────────────────────────────────────────


def _emit(report: Any, args: argparse.Namespace) -> None:
    markdown = to_markdown(report)
    if args.markdown:
        Path(args.markdown).write_text(markdown, encoding="utf-8")
    if args.junit:
        Path(args.junit).write_text(to_junit(report), encoding="utf-8")
    if args.json:
        Path(args.json).write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    if args.github:
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write(markdown + "\n")
        output = os.environ.get("GITHUB_OUTPUT")
        if output:
            with open(output, "a", encoding="utf-8") as fh:
                fh.write(f"decision={report.decision.value}\n")
                fh.write(f"check-id={report.check_id}\n")
                fh.write(f"headline={report.headline}\n")
    if not args.quiet:
        print(to_text(report))


def _cmd_replay(args: argparse.Namespace) -> int:
    store = load_golden(_golden_path(args))
    result, _ = asyncio.run(
        replay(
            store,
            strict=args.strict,
            repeats=args.repeats,
            on_divergence=args.on_divergence,
            live=args.live,
            concurrency=args.concurrency,
            label=args.label,
        )
    )
    write_result(result, Path(args.out))
    counts: dict[str, int] = {}
    for o in result.outcomes:
        counts[o.status] = counts.get(o.status, 0) + 1
    print(f"replayed {len(result.outcomes)} cases → {args.out} {counts}")
    return EXIT_PASS


def _cmd_compare(args: argparse.Namespace) -> int:
    policy = _policy(args)
    baseline = read_result(Path(args.baseline))
    candidate = read_result(Path(args.candidate))
    store = load_golden(_golden_path(args))
    report = evaluate(baseline, candidate, policy, store.manifest, label=args.label)
    _emit(report, args)
    return report.exit_code


def _cmd_check(args: argparse.Namespace) -> int:
    policy = _policy(args)
    baseline = read_result(Path(args.baseline)) if args.baseline else None
    report, base, candidate, trajectories = asyncio.run(
        run_check(
            policy,
            golden_dir=_golden_path(args),
            baseline=baseline,
            repeats=args.repeats,
            on_divergence=args.on_divergence,
            live=args.live,
            concurrency=args.concurrency,
            label=args.label,
        )
    )
    if not args.no_save:
        path = save_check(report, base, candidate, trajectories)
        if not args.quiet:
            print(f"saved {path}")
    _emit(report, args)
    return report.exit_code


def _cmd_checks(args: argparse.Namespace) -> int:
    rows = list_checks()
    if args.json_out:
        _print_json([r.model_dump(mode="json") for r in rows])
        return EXIT_PASS
    for r in rows:
        print(
            f"{r.check_id}  {r.created_at:%Y-%m-%d %H:%M}  {r.decision.value:<5}  "
            f"{r.label:<28} {r.headline}"
        )
    return EXIT_PASS


def _cmd_report(args: argparse.Namespace) -> int:
    report = load_check(args.check_id)
    if args.format == "markdown":
        print(to_markdown(report))
    elif args.format == "junit":
        print(to_junit(report), end="")
    elif args.format == "json":
        print(report.model_dump_json(indent=2))
    else:
        print(to_text(report))
    return EXIT_PASS


def _cmd_mutations(_: argparse.Namespace) -> int:
    for m in MUTATIONS:
        rules = ", ".join(sorted(m.expected_rules)) or "-"
        drift = ", ".join(sorted(m.expected_drift)) or "-"
        print(f"{m.id:<24} {m.expected.value:<5}  rules: {rules:<70} drift: {drift}")
    return EXIT_PASS


def _cmd_selftest(args: argparse.Namespace) -> int:
    mutations = [get_mutation(m) for m in args.only] if args.only else MUTATIONS
    report = asyncio.run(
        run_selftest(
            mutations,
            concurrency=args.concurrency,
            golden_dir=Path(args.golden) if args.golden else None,
            save=not args.no_save,
        )
    )
    if not args.no_save:
        save_selftest(report)
    if args.json_out:
        _print_json(report.model_dump(mode="json"))
    else:
        for r in report.results:
            status = "ok  " if r.ok else "FAIL"
            actual = r.actual.value if r.actual else "none"
            tool = f"{r.tool_call_delta * 100:+.1f}pp" if r.tool_call_delta is not None else "-"
            passed = f"{r.pass_rate_delta * 100:+.1f}pp" if r.pass_rate_delta is not None else "-"
            print(
                f"{status} {r.mutation_id:<24} expected {r.expected.value:<5} got {actual:<5} "
                f"tool-call {tool:>8} pass {passed:>8} regressed {r.regressed:>3}  "
                f"{r.duration_s:.1f}s"
            )
            for p in r.problems:
                print(f"       ↳ {p}")
        print(
            f"\nself-test {'PASSED' if report.passed else 'FAILED'}: "
            f"{report.n_ok}/{len(report.results)} mutations judged correctly"
        )
    return EXIT_PASS if report.passed else EXIT_BLOCK


# ── parser ────────────────────────────────────────────────────────────────


def _add_policy_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--policy", help="gate policy TOML (default: the packaged gate.toml)")
    p.add_argument(
        "--threshold",
        type=float,
        help="override the tool-call accuracy max drop (fraction, e.g. 0.02); blocks",
    )
    p.add_argument("--strict", action="store_true", help="grade with MAJOR findings failing")


def _add_output_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--label", default="working-tree", help="context label, e.g. pr-123")
    p.add_argument("--markdown", help="write the PR-comment Markdown here")
    p.add_argument("--junit", help="write JUnit XML here")
    p.add_argument("--json", help="write the full JSON report here")
    p.add_argument(
        "--github",
        action="store_true",
        help="append the report to $GITHUB_STEP_SUMMARY and set step outputs",
    )
    p.add_argument("--quiet", action="store_true")


def _add_replay_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--repeats", type=int, default=1, help="reruns per case (majority vote)")
    p.add_argument(
        "--on-divergence",
        choices=["driver", "fail"],
        default="driver",
        help="after a cassette miss: continue with the golden's driver, or mark unreplayable",
    )
    p.add_argument(
        "--live",
        action="store_true",
        help="let a live model take over after a divergence (model:<id> goldens; needs a key)",
    )
    p.add_argument("--concurrency", type=int, default=8)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="regression-gate", description=PROJECT.title)
    parser.add_argument("--golden", help="golden store directory (default: the packaged one)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("info", help="print project metadata as JSON")

    golden = sub.add_parser("golden", help="show, verify or capture the golden store")
    gsub = golden.add_subparsers(dest="golden_command", required=True)
    gsub.add_parser("show", help="print the golden manifest")
    gsub.add_parser("verify", help="integrity check + re-grade with the current grader")
    cap = gsub.add_parser("capture", help="record goldens from an approved driver")
    cap.add_argument("--driver", default="scripted:reference")
    cap.add_argument("--split", choices=["dev", "test"])
    cap.add_argument("--pack", choices=["compliance", "procurement"])
    cap.add_argument("--out", help="write here instead of over the store")
    cap.add_argument("--concurrency", type=int, default=8)
    cap.add_argument("--check", action="store_true", help="re-capture and fail if anything differs")

    rep = sub.add_parser("replay", help="replay the goldens against this checkout")
    _add_replay_args(rep)
    rep.add_argument("--strict", action="store_true")
    rep.add_argument("--label", default="candidate")
    rep.add_argument("--out", required=True, help="where to write the replay result JSON")

    cmp_ = sub.add_parser("compare", help="gate a candidate replay against a baseline replay")
    cmp_.add_argument("baseline")
    cmp_.add_argument("candidate")
    _add_policy_args(cmp_)
    _add_output_args(cmp_)

    chk = sub.add_parser("check", help="replay the goldens and gate this checkout")
    _add_policy_args(chk)
    _add_replay_args(chk)
    _add_output_args(chk)
    chk.add_argument(
        "--baseline",
        help="baseline replay JSON (e.g. from the base branch); default: the goldens",
    )
    chk.add_argument("--no-save", action="store_true", help="do not store the check")

    lst = sub.add_parser("checks", help="list saved checks")
    lst.add_argument("--json", dest="json_out", action="store_true")
    rpt = sub.add_parser("report", help="render a saved check")
    rpt.add_argument("check_id")
    rpt.add_argument("--format", choices=["text", "markdown", "junit", "json"], default="text")

    sub.add_parser("mutations", help="list the labelled source mutations")
    st = sub.add_parser("selftest", help="validate the gate against labelled source mutations")
    st.add_argument("--only", nargs="+", help="mutation ids to run")
    st.add_argument("--concurrency", type=int, default=4)
    st.add_argument("--no-save", action="store_true")
    st.add_argument("--json", dest="json_out", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "info":
            _print_json(PROJECT.model_dump(mode="json"))
            return EXIT_PASS
        handlers = {
            "golden": _cmd_golden,
            "replay": _cmd_replay,
            "compare": _cmd_compare,
            "check": _cmd_check,
            "checks": _cmd_checks,
            "report": _cmd_report,
            "mutations": _cmd_mutations,
            "selftest": _cmd_selftest,
        }
        return handlers[args.command](args)
    except (
        FileNotFoundError,
        GoldenIntegrityError,
        ComparisonError,
        CheckNotFoundError,
        AgentSpecError,
        AgentsNotFoundError,
        ValueError,
        KeyError,
    ) as exc:
        print(f"regression-gate: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except Exception:
        # Python exits 1 on an uncaught exception, which CI would read as BLOCK.
        # A crash of the gate itself is an error (2), never a verdict on the PR.
        traceback.print_exc()
        print("regression-gate: internal error (see traceback above)", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
