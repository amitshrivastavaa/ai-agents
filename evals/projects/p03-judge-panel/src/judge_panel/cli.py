"""``judge-panel`` — a calibrated LLM-as-a-judge panel from the command line.

Offline, the panel is three simulated judges with planted biases, graded
against Project 08's simulated expert panel (no key, no network). Typical use::

    judge-panel run --save                       # offline panel, full report
    judge-panel run --live --budget 5 --save     # the default live panel, $5 cap
    judge-panel run --judge claude-opus-5-5:anthropic --budget 2
    judge-panel bias-report jp-…                 # position / verbosity / self-preference
    judge-panel calibrate jp-…                   # score and confidence maps
    judge-panel export jp-… --out labels.jsonl   # judge labels for Project 08
    judge-panel selftest --save

``run`` exits 2 when the calibrated panel's κ falls short of the experts'.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from evalkit.logging import configure_logging
from judge_panel import PROJECT
from judge_panel.judges import LIVE_PANEL
from judge_panel.reference import ReferenceSpec
from judge_panel.rubric import DEFAULT_RUBRIC
from judge_panel.run import (
    PanelRun,
    PanelRunSpec,
    RunError,
    export_jsonl,
    list_runs,
    load,
    load_labels,
    run_panel,
    save,
)
from judge_panel.schemas import JudgeSpec
from judge_panel.selftest import run_selftest, save_selftest
from judge_panel.simulate import OFFLINE_PANEL

OFFLINE_NOTE = (
    "Offline: simulated judges with planted biases, graded against Project 08's simulated "
    "expert panel. The numbers describe this pipeline, not any real model."
)


def _out(obj: Any) -> None:
    json.dump(obj, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")


def _judge(text: str) -> JudgeSpec:
    """``model[:family[:id]]``; the family defaults to the model's vendor."""
    parts = text.split(":")
    if parts[0] == "simulated" and len(parts) >= 2:
        name = parts[1]
        match = [s for s in OFFLINE_PANEL if s.model == f"simulated:{name}"]
        if not match:
            raise argparse.ArgumentTypeError(f"unknown simulated judge {name!r}")
        return match[0]
    model = parts[0]
    known = {s.model: s for s in LIVE_PANEL}
    if model in known and len(parts) == 1:
        return known[model]
    family = parts[1] if len(parts) > 1 else model.split("-")[0]
    ident = parts[2] if len(parts) > 2 else model.replace(".", "-")
    try:
        return JudgeSpec(id=ident, model=model, family=family, label=model)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _f(v: float | None, fmt: str = ".3f") -> str:
    return "—" if v is None else format(v, fmt)


def _print_summary(run: PanelRun) -> None:
    c = run.acceptance.comparison
    print(f"{run.id}  {run.name}  [{run.mode}]")
    print(f"  reference: {run.reference_name}; rubric {run.rubric_version}")
    print(
        f"  experts' α {_f(run.experts_alpha.value if run.experts_alpha else None)}; "
        f"judges' α {_f(run.judges_alpha.value if run.judges_alpha else None)}"
    )
    print("  κ with an individual expert (test split):")
    for a in run.ablation:
        k = a.kappa.panel_vs_experts if a.kappa else None
        print(
            f"    {a.label:<52} {_f(k.value if k else None)}"
            + (f" [{k.lower:.3f}, {k.upper:.3f}]" if k else "")
        )
    if c is not None:
        print(
            f"  experts with each other: {c.experts_vs_experts.value:.3f}; panel − experts "
            f"{c.difference.value:+.3f} [{c.difference.lower:+.3f}, {c.difference.upper:+.3f}]"
        )
    q = run.queue
    print(
        f"  review queue: {q.queued_cells} cells on {q.queued_items} replies; error rate "
        f"{_f(q.error_rate_queued, '.0%')} vs {_f(q.error_rate_rest, '.0%')} elsewhere"
    )
    print(f"  acceptance: {'PASS' if run.acceptance.panel_kappa_reaches_experts else 'FAIL'}")
    if run.spent_usd:
        print(f"  spent ${run.spent_usd:.4f} of ${run.budget_usd or 0:.2f}")
    if run.failures:
        print(f"  {len(run.failures)} failed calls (see `judge-panel show {run.id}`)")
    for n in run.notes:
        print(f"  note: {n}")


def _bias(run: PanelRun) -> dict[str, Any]:
    return {
        r.judge.id: {
            "position": r.position.model_dump(mode="json") if r.position else None,
            "verbosity": r.verbosity.model_dump(mode="json"),
            "self_preference": r.self_preference.model_dump(mode="json"),
            "leniency": r.leniency,
            "excluded_on_own_family": r.model.excluded_on_own_family,
        }
        for r in run.judges
    }


def _calibration(run: PanelRun) -> dict[str, Any]:
    return {
        r.judge.id: {
            "verbosity_slope": r.model.verbosity_slope,
            "score_map": r.model.score_map.model_dump(mode="json") if r.model.score_map else None,
            "criterion_maps": {
                k: v.model_dump(mode="json") for k, v in r.model.criterion_maps.items()
            },
            "confidence": r.confidence.model_dump(mode="json"),
        }
        for r in run.judges
    }


def _load(run_id: str) -> PanelRun:
    try:
        run = load(run_id)
    except RunError as exc:
        raise SystemExit(str(exc)) from exc
    if run is None:
        raise SystemExit(f"no stored run {run_id!r}")
    return run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="judge-panel", description=PROJECT.title)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("info", help="print project metadata as JSON")
    sub.add_parser("rubric", help="print the panel rubric as judges see it")

    p = sub.add_parser("run", help="judge the reference set, debias, calibrate, report")
    p.add_argument("--name")
    p.add_argument("--live", action="store_true", help="use the default live panel")
    p.add_argument(
        "--judge",
        action="append",
        type=_judge,
        default=None,
        help="model[:family[:id]] or simulated:alpha|beta|gamma (repeatable)",
    )
    p.add_argument("--budget", type=float, help="hard spend cap in USD (required for live)")
    p.add_argument("--labelset", help="use a stored Project 08 label set instead")
    p.add_argument("--n-base", type=int, default=300)
    p.add_argument("--quality-pairs", type=int, default=120)
    p.add_argument("--verbosity-probes", type=int, default=80)
    p.add_argument("--exclude-self", choices=["always", "flagged", "never"], default="flagged")
    p.add_argument("--no-length-normalise", action="store_true")
    p.add_argument("--no-pairwise", action="store_true")
    p.add_argument("--spread", type=float, default=1.0, help="review-queue spread threshold")
    p.add_argument("--concurrency", type=int, default=8)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--save", action="store_true")
    p.add_argument("--json", action="store_true", help="print the full report as JSON")

    sub.add_parser("runs", help="list stored runs")
    s = sub.add_parser("show", help="print a stored run")
    s.add_argument("run_id")
    s.add_argument("--json", action="store_true")
    b = sub.add_parser("bias-report", help="position, verbosity and self-preference per judge")
    b.add_argument("run_id")
    c = sub.add_parser("calibrate", help="the fitted score and confidence maps of a run")
    c.add_argument("run_id")
    e = sub.add_parser("export", help="judge and panel labels as JSONL for Project 08")
    e.add_argument("run_id")
    e.add_argument("--out", type=Path)
    e.add_argument("--judges-only", action="store_true")
    t = sub.add_parser("selftest", help="check the panel finds the planted biases")
    t.add_argument("--save", action="store_true")

    args = parser.parse_args(argv)
    configure_logging()

    if args.command == "info":
        _out(PROJECT.model_dump(mode="json"))
        return 0
    if args.command == "rubric":
        print(f"{DEFAULT_RUBRIC.version}\n\n{DEFAULT_RUBRIC.render()}")
        return 0
    if args.command == "run":
        judges = args.judge or (list(LIVE_PANEL) if args.live else list(OFFLINE_PANEL))
        try:
            spec = PanelRunSpec(
                name=args.name,
                reference=ReferenceSpec(
                    n_base=args.n_base,
                    quality_pairs=args.quality_pairs,
                    verbosity_probes=args.verbosity_probes,
                    seed=args.seed,
                ),
                labelset=args.labelset,
                judges=judges,
                budget_usd=args.budget,
                concurrency=args.concurrency,
                spread_threshold=args.spread,
                length_normalise=not args.no_length_normalise,
                exclude_self=args.exclude_self,
                pairwise=not args.no_pairwise,
                seed=args.seed,
            )
        except ValueError as exc:
            raise SystemExit(f"invalid run: {exc}") from exc
        if not spec.live:
            print(OFFLINE_NOTE, file=sys.stderr)

        shown = [0]

        def progress(done: int, total: int) -> None:
            if done == total or done - shown[0] >= total / 10:
                shown[0] = done
                print(f"  {done}/{total} judgements", file=sys.stderr)

        try:
            run, labels = asyncio.run(run_panel(spec, progress=progress))
        except RunError as exc:
            raise SystemExit(f"run refused: {exc}") from exc
        if args.save:
            print(f"saved {save(run, labels)}", file=sys.stderr)
        if args.json:
            _out(run.model_dump(mode="json"))
        else:
            _print_summary(run)
        return 0 if run.acceptance.panel_kappa_reaches_experts else 2
    if args.command == "runs":
        for r in list_runs():
            print(
                f"{r.id}  {r.created_at[:19]}  {r.mode:<9} panel κ {_f(r.panel_kappa)} vs "
                f"experts {_f(r.experts_kappa)}  {'PASS' if r.passed else 'FAIL'}  {r.name}"
            )
        return 0
    if args.command == "show":
        run = _load(args.run_id)
        if args.json:
            _out(run.model_dump(mode="json"))
        else:
            _print_summary(run)
        return 0
    if args.command == "bias-report":
        _out(_bias(_load(args.run_id)))
        return 0
    if args.command == "calibrate":
        _out(_calibration(_load(args.run_id)))
        return 0
    if args.command == "export":
        run = _load(args.run_id)
        stored = load_labels(run.id)
        if stored is None:
            raise SystemExit(f"labels for {run.id} are missing")
        text = export_jsonl(run, stored, include_panel=not args.judges_only)
        if args.out:
            args.out.write_text(text, "utf-8")
            print(f"wrote {len(text.splitlines())} lines to {args.out}", file=sys.stderr)
        else:
            sys.stdout.write(text)
        return 0
    if args.command == "selftest":
        report = run_selftest(lambda name: print(f"  checking {name}…", file=sys.stderr))
        for ch in report.checks:
            print(f"{'PASS' if ch.passed else 'FAIL'}  {ch.name}: {ch.detail}")
        if args.save:
            print(f"saved {save_selftest(report)}", file=sys.stderr)
        return 0 if report.passed else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
