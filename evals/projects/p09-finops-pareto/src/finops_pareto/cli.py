"""Command-line entry point for Project 09 — FinOps Pareto.

    finops-pareto configs                       # the default config grid, with versions & prices
    finops-pareto sweep --n-cases 300           # run every config on the same stratified sample
    finops-pareto frontier --target 0.95        # frontier + CI-safe selection (latest sweep)
    finops-pareto export <sweep-id> --out dir   # frontier.json/.csv/.png and cases.csv
    finops-pareto selftest                      # planted-truth checks

Without an API key, sweeps use the simulated backend and say so in every
output. ``--backend live`` calls the real provider and requires ``--max-cost``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from evalkit.config import get_settings
from evalkit.providers.pricing import get_price
from evalkit.schemas import Split
from finops_pareto import PROJECT
from finops_pareto.configs import DEFAULT_CONFIGS, PROMPTS, load_configs
from finops_pareto.exports import cases_csv, frontier_csv, frontier_json, frontier_png
from finops_pareto.select import ConfigSelection
from finops_pareto.selftest import run_selftest, save_selftest
from finops_pareto.simulate import DEFAULT_SIMULATION
from finops_pareto.sweep import (
    ParetoSweep,
    ParetoSweepSpec,
    SweepError,
    list_sweeps,
    load_sweep,
    reselect,
    run_sweep,
    save_sweep,
)
from golden_dataset.repository import DatasetNotFoundError, DatasetRepository

SIM_NOTE = (
    "SIMULATED sweep: answers, tokens and latency come from an offline behavioural model, "
    "not from calling the models. Costs are exact price-book arithmetic on those tokens."
)


def _out(obj: object) -> None:
    json.dump(obj, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")


def _usd(v: float) -> str:
    return f"${v:.5f}" if v < 0.1 else f"${v:,.3f}"


def _print_frontier(sweep: ParetoSweep, sel: ConfigSelection) -> None:
    a = sweep.analysis
    if sweep.simulated:
        print(f"!! {SIM_NOTE}\n")
    print(
        f"sweep {sweep.id} · {sweep.dataset_name}@{sweep.dataset_version} · "
        f"n={len(sweep.case_ids)} · backend={sweep.backend}"
    )
    acc_head = f"accuracy [{a.confidence:.0%} CI]"
    head = (
        f"{'config':16} {acc_head:24} {'cost/task':>10} {'cost/correct':>12} "
        f"{'p50 ms':>8} {'p95 ms':>8} {'P(front)':>8}  status"
    )
    print(head)
    print("-" * len(head))
    rows = sorted(sweep.runs, key=lambda r: a.estimates[r.config.id].cost_per_task.value)
    for r in rows:
        cid = r.config.id
        e = a.estimates[cid]
        acc = f"{e.accuracy.value:6.1%} [{e.accuracy.lower:.1%}, {e.accuracy.upper:.1%}]"
        cpc = _usd(e.cost_per_correct_task.value) if e.cost_per_correct_task else "—"
        p50 = f"{e.latency_p50_ms.value:,.0f}" if e.latency_p50_ms else "—"
        p95 = f"{e.latency_p95_ms.value:,.0f}" if e.latency_p95_ms else "—"
        tags = []
        if cid == sel.chosen:
            tags.append("SELECTED")
        if cid == sel.naive_choice and sel.naive_is_unsafe:
            tags.append("naive pick (unsafe)")
        tags.append(
            "frontier" if cid in a.frontier else "dominated by " + ",".join(a.dominated_by[cid])
        )
        if not r.reconciliation.ok:
            tags.append("COST NOT RECONCILED")
        print(
            f"{cid:16} {acc:24} {_usd(e.cost_per_task.value):>10} {cpc:>12} {p50:>8} {p95:>8} "
            f"{e.frontier_probability:8.0%}  {'; '.join(tags)}"
        )
    print()
    print(sel.explanation)
    if sel.saving_vs_most_accurate is not None and sel.most_accurate:
        print(f"Saving vs {sel.most_accurate}: {sel.saving_vs_most_accurate:.1%} per task.")
    for rej in sel.rejections:
        if rej.reason == "lower_bound_below_target" and rej.cases_needed:
            print(
                f"  {rej.config_id}: point {rej.accuracy:.1%} clears the target but the bound "
                f"({rej.lower:.1%}) does not; it would at ~{rej.cases_needed} graded cases "
                "if this accuracy held."
            )
    for w in sweep.warnings:
        print(f"warning: {w}")


def _resolve(data_dir: Path, sid: str | None) -> ParetoSweep:
    if sid:
        return load_sweep(data_dir, sid)
    sweeps = list_sweeps(data_dir)
    if not sweeps:
        raise KeyError("no sweeps yet; run `finops-pareto sweep` first")
    return load_sweep(data_dir, sweeps[0].id)


def _export(sweep: ParetoSweep, out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "frontier.json": frontier_json(sweep).encode(),
        "frontier.csv": frontier_csv(sweep).encode(),
        "cases.csv": cases_csv(sweep).encode(),
        "frontier.png": frontier_png(sweep),
    }
    paths = []
    for name, data in files.items():
        p = out / name
        p.write_bytes(data)
        paths.append(p)
    return paths


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="finops-pareto", description=PROJECT.title)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("info", help="print project metadata as JSON")

    p_cfg = sub.add_parser("configs", help="list the default configs (or a config file)")
    p_cfg.add_argument("--file", type=Path, help="JSON list of configs to validate and show")
    p_cfg.add_argument("--json", action="store_true")
    sub.add_parser("prompts", help="list the versioned prompt variants")
    sub.add_parser("simulation", help="print the simulated backend's behavioural assumptions")

    p_sw = sub.add_parser("sweep", help="run every config on the same stratified case sample")
    p_sw.add_argument("--configs", type=Path, help="JSON list of configs (default: built-in five)")
    p_sw.add_argument("--n-cases", type=int, default=300)
    p_sw.add_argument("--splits", default="dev,test", help="comma-separated (default dev,test)")
    p_sw.add_argument("--seed", type=int, default=7)
    p_sw.add_argument("--target", type=float, default=0.95)
    p_sw.add_argument("--confidence", type=float, default=0.95)
    p_sw.add_argument(
        "--objective", choices=("cost_per_task", "cost_per_correct_task"), default="cost_per_task"
    )
    p_sw.add_argument("--backend", choices=("simulated", "live"), default="simulated")
    p_sw.add_argument("--max-cost", type=float, help="hard USD cap (required for --backend live)")
    p_sw.add_argument("--resamples", type=int, default=2000)
    p_sw.add_argument("--concurrency", type=int, default=8)
    p_sw.add_argument("--out", type=Path, help="also write the exports to this directory")
    p_sw.add_argument("--json", action="store_true", help="print the sweep summary as JSON")

    sub.add_parser("sweeps", help="list stored sweeps")

    p_fr = sub.add_parser("frontier", help="frontier table and CI-safe selection")
    p_fr.add_argument("sweep_id", nargs="?", help="default: the latest sweep")
    p_fr.add_argument("--target", type=float, help="re-select at this accuracy target")
    p_fr.add_argument("--objective", choices=("cost_per_task", "cost_per_correct_task"))
    p_fr.add_argument("--format", choices=("table", "json", "csv"), default="table")
    p_fr.add_argument("--png", type=Path, help="also write the frontier chart here")
    p_fr.add_argument(
        "--fail-if-none", action="store_true", help="exit 2 when no config meets the target"
    )

    p_ex = sub.add_parser("export", help="write frontier.json/.csv/.png and cases.csv")
    p_ex.add_argument("sweep_id", nargs="?")
    p_ex.add_argument("--out", type=Path, required=True)

    p_st = sub.add_parser("selftest", help="planted-truth checks of sweep, frontier and selection")
    p_st.add_argument("--save", action="store_true", help="store the result for the API/UI")
    p_st.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    data_dir = get_settings().data_dir

    if args.command == "info":
        _out(PROJECT.model_dump(mode="json"))
        return 0

    if args.command == "configs":
        configs = load_configs(args.file) if args.file else DEFAULT_CONFIGS
        if args.json:
            _out([c.model_dump(mode="json") for c in configs])
            return 0
        for c in configs:
            price = get_price(c.model)
            print(
                f"{c.id:16} {c.version}  {c.spec:42} in ${price.input:g}/Mtok "
                f"out ${price.output:g}/Mtok  max_tokens={c.max_tokens}"
            )
        return 0

    if args.command == "prompts":
        _out(
            {k: v.model_dump(mode="json") | {"text_hash": v.text_hash} for k, v in PROMPTS.items()}
        )
        return 0

    if args.command == "simulation":
        _out(DEFAULT_SIMULATION.model_dump(mode="json"))
        return 0

    if args.command == "sweep":
        try:
            spec = ParetoSweepSpec(
                configs=load_configs(args.configs) if args.configs else DEFAULT_CONFIGS,
                n_cases=args.n_cases,
                splits=tuple(Split(s.strip()) for s in args.splits.split(",") if s.strip()),
                seed=args.seed,
                target=args.target,
                confidence=args.confidence,
                objective=args.objective,
                backend=args.backend,
                max_cost_usd=args.max_cost,
                n_resamples=args.resamples,
                concurrency=args.concurrency,
            )
            ds = DatasetRepository(data_dir).load(spec.dataset, spec.dataset_version)
            sweep = asyncio.run(run_sweep(spec, ds))
        except (SweepError, DatasetNotFoundError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        path = save_sweep(sweep, data_dir)
        if args.out:
            for p in _export(sweep, args.out):
                print(f"wrote {p}", file=sys.stderr)
        if args.json:
            from finops_pareto.sweep import summarize

            _out(summarize(sweep).model_dump(mode="json"))
        else:
            _print_frontier(sweep, sweep.selection)
            print(f"\nsaved {path}")
        return 0

    if args.command == "sweeps":
        for s in list_sweeps(data_dir):
            flag = "SIMULATED" if s.simulated else "live"
            print(
                f"{s.id}  {s.created_at:%Y-%m-%d %H:%M}  {flag:9} {s.dataset}  n={s.n_cases} "
                f"configs={s.n_configs}  target={s.target:.0%}  chosen={s.chosen or '—'}"
            )
        return 0

    if args.command == "frontier":
        try:
            sweep = _resolve(data_dir, args.sweep_id)
        except KeyError as exc:
            print(f"error: {exc.args[0] if exc.args else exc}", file=sys.stderr)
            return 1
        sel = sweep.selection
        if args.target is not None or args.objective is not None:
            sel = reselect(sweep, target=args.target or sweep.spec.target, objective=args.objective)
            sweep = sweep.model_copy(update={"selection": sel})
        if args.format == "json":
            sys.stdout.write(frontier_json(sweep) + "\n")
        elif args.format == "csv":
            sys.stdout.write(frontier_csv(sweep))
        else:
            _print_frontier(sweep, sel)
        if args.png:
            args.png.write_bytes(frontier_png(sweep))
            print(f"wrote {args.png}", file=sys.stderr)
        return 2 if args.fail_if_none and sel.chosen is None else 0

    if args.command == "export":
        try:
            sweep = _resolve(data_dir, args.sweep_id)
        except KeyError as exc:
            print(f"error: {exc.args[0] if exc.args else exc}", file=sys.stderr)
            return 1
        for p in _export(sweep, args.out):
            print(f"wrote {p}")
        return 0

    if args.command == "selftest":
        result = run_selftest(data_dir)
        if args.save:
            save_selftest(result, data_dir)
        if args.json:
            _out(result.model_dump(mode="json"))
        else:
            for chk in result.checks:
                print(f"[{'PASS' if chk.passed else 'FAIL'}] {chk.name}: {chk.detail}")
            n_ok = sum(chk.passed for chk in result.checks)
            print(f"\n{n_ok}/{len(result.checks)} checks passed")
        return 0 if result.passed else 1

    return 2  # pragma: no cover - argparse enforces the choices


if __name__ == "__main__":
    raise SystemExit(main())
