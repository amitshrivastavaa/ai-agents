"""Export a sweep's frontier as JSON, CSV (per config and per case) and PNG.

The PNG is a static figure, so it carries everything the interactive chart
puts in tooltips and the table view: every config direct-labelled, both
intervals drawn as error bars, the target line, the selected config marked,
and — for a simulated sweep — the word "SIMULATED" in the title, because a
figure travels without the page that explains it.
"""

from __future__ import annotations

import csv
import io
import json
from typing import Any

from finops_pareto.sweep import ParetoSweep

CONFIG_COLUMNS = (
    "config_id",
    "label",
    "model",
    "prompt",
    "prompt_version",
    "effort",
    "max_tokens",
    "config_version",
    "n_graded",
    "n_correct",
    "n_errors",
    "accuracy",
    "accuracy_lower",
    "accuracy_upper",
    "cost_per_task_usd",
    "cost_per_task_lower_usd",
    "cost_per_task_upper_usd",
    "cost_per_correct_task_usd",
    "latency_p50_ms",
    "latency_p95_ms",
    "total_cost_usd",
    "on_frontier",
    "frontier_probability",
    "eligible",
    "selected",
    "naive_choice",
    "reconciled",
    "simulated",
)

CASE_COLUMNS = (
    "config_id",
    "case_id",
    "stratum",
    "verdict",
    "correct",
    "failure",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "cost_usd",
    "latency_ms",
)


def config_rows(sweep: ParetoSweep) -> list[dict[str, Any]]:
    a, sel = sweep.analysis, sweep.selection
    rows = []
    for run in sweep.runs:
        c = run.config
        e = a.estimates[c.id]
        rows.append(
            {
                "config_id": c.id,
                "label": c.label,
                "model": c.model,
                "prompt": c.prompt,
                "prompt_version": c.prompt_variant.version,
                "effort": c.effort or "",
                "max_tokens": c.max_tokens,
                "config_version": c.version,
                "n_graded": e.n_graded,
                "n_correct": e.n_correct,
                "n_errors": e.n_errors,
                "accuracy": round(e.accuracy.value, 6),
                "accuracy_lower": round(e.accuracy.lower, 6),
                "accuracy_upper": round(e.accuracy.upper, 6),
                "cost_per_task_usd": round(e.cost_per_task.value, 8),
                "cost_per_task_lower_usd": round(e.cost_per_task.lower, 8),
                "cost_per_task_upper_usd": round(e.cost_per_task.upper, 8),
                "cost_per_correct_task_usd": (
                    round(e.cost_per_correct_task.value, 8) if e.cost_per_correct_task else ""
                ),
                "latency_p50_ms": round(e.latency_p50_ms.value, 1) if e.latency_p50_ms else "",
                "latency_p95_ms": round(e.latency_p95_ms.value, 1) if e.latency_p95_ms else "",
                "total_cost_usd": round(e.total_cost_usd, 8),
                "on_frontier": c.id in a.frontier,
                "frontier_probability": round(e.frontier_probability, 4),
                "eligible": c.id in sel.eligible,
                "selected": c.id == sel.chosen,
                "naive_choice": c.id == sel.naive_choice,
                "reconciled": run.reconciliation.ok,
                "simulated": sweep.simulated,
            }
        )
    return rows


def _csv(columns: tuple[str, ...], rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(columns), lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow(
            {k: ("true" if v is True else "false" if v is False else v) for k, v in r.items()}
        )
    return buf.getvalue()


def frontier_csv(sweep: ParetoSweep) -> str:
    return _csv(CONFIG_COLUMNS, config_rows(sweep))


def cases_csv(sweep: ParetoSweep) -> str:
    rows = []
    for run in sweep.runs:
        for c in run.cases:
            rows.append(
                {
                    "config_id": run.config.id,
                    "case_id": c.case_id,
                    "stratum": c.stratum,
                    "verdict": c.verdict.value,
                    "correct": "" if c.correct is None else c.correct,
                    "failure": c.failure or "",
                    "input_tokens": c.input_tokens,
                    "output_tokens": c.output_tokens,
                    "cache_read_tokens": c.cache_read_tokens,
                    "cache_write_tokens": c.cache_write_tokens,
                    "cost_usd": "" if c.cost_usd is None else repr(c.cost_usd),
                    "latency_ms": "" if c.latency_ms is None else round(c.latency_ms, 1),
                }
            )
    return _csv(CASE_COLUMNS, rows)


def frontier_json(sweep: ParetoSweep) -> str:
    """The frontier report: configs, band and selection (without per-case rows)."""
    payload = {
        "sweep_id": sweep.id,
        "created_at": sweep.created_at.isoformat(),
        "backend": sweep.backend,
        "simulated": sweep.simulated,
        "dataset": f"{sweep.dataset_name}@{sweep.dataset_version}",
        "dataset_fingerprint": sweep.dataset_fingerprint,
        "n_cases": len(sweep.case_ids),
        "confidence": sweep.analysis.confidence,
        "n_resamples": sweep.analysis.n_resamples,
        "configs": config_rows(sweep),
        "frontier": sweep.analysis.frontier,
        "band": [b.model_dump(mode="json") for b in sweep.analysis.band],
        "selection": sweep.selection.model_dump(mode="json"),
        "warnings": sweep.warnings,
    }
    return json.dumps(payload, indent=2)


# Same tokens as the web theme (light mode): one hue for the single series.
_BLUE = "#257de0"
_INK = "#242424"
_MUTED = "#737373"
_GRID = "#e7e7e7"
_AXIS = "#c2c2c2"


def frontier_png(sweep: ParetoSweep, *, dpi: int = 160) -> bytes:
    # The object-oriented Figure API keeps no global pyplot state, so concurrent
    # renders (API worker threads) cannot interfere with each other.
    from matplotlib.figure import Figure
    from matplotlib.ticker import FuncFormatter, PercentFormatter

    a, sel = sweep.analysis, sweep.selection
    fig = Figure(figsize=(9, 5.6), dpi=dpi)
    ax = fig.subplots()
    ax.set_xscale("log")
    band = a.band
    if band:
        xs = [b.budget_usd for b in band]
        ax.fill_between(
            xs,
            [b.lower for b in band],
            [b.upper for b in band],
            step="post",
            color=_BLUE,
            alpha=0.12,
            linewidth=0,
            label=f"Best accuracy within budget ({a.confidence:.0%} band)",
        )
    front = [
        (a.estimates[c].cost_per_task.value, a.estimates[c].accuracy.value) for c in a.frontier
    ]
    if front:
        ax.step(
            [x for x, _ in front],
            [y for _, y in front],
            where="post",
            color=_BLUE,
            linewidth=2,
            label="Pareto frontier (point estimates)",
        )
    for run in sweep.runs:
        cid = run.config.id
        e = a.estimates[cid]
        if e.n_graded == 0:
            continue
        x, y = e.cost_per_task.value, e.accuracy.value
        on = cid in a.frontier
        ax.errorbar(
            x,
            y,
            xerr=[[x - e.cost_per_task.lower], [e.cost_per_task.upper - x]],
            yerr=[[y - e.accuracy.lower], [e.accuracy.upper - y]],
            fmt="o",
            markersize=8,
            markerfacecolor=_BLUE if on else "white",
            markeredgecolor=_BLUE,
            markeredgewidth=2,
            ecolor=_BLUE,
            elinewidth=1,
            capsize=0,
            zorder=3,
        )
        if cid == sel.chosen:
            ax.plot(x, y, "o", markersize=16, markerfacecolor="none",
                    markeredgecolor=_INK, markeredgewidth=1.5, zorder=4)  # fmt: skip
        tag = " (selected)" if cid == sel.chosen else "" if on else " (dominated)"
        # Frontier labels sit above-left of the step, dominated ones below-right.
        ax.annotate(
            f"{cid}{tag}",
            (x, y),
            xytext=(-6, 10) if on else (8, -16),
            textcoords="offset points",
            ha="right" if on else "left",
            fontsize=9,
            color=_INK,
            fontweight="bold" if cid == sel.chosen else "normal",
        )
    ax.axhline(sel.target, color=_MUTED, linestyle="--", linewidth=1)
    ax.annotate(
        f"target {sel.target:.0%} — the CI lower bound must clear it",
        (0, sel.target),
        xycoords=("axes fraction", "data"),
        xytext=(4, -12),
        textcoords="offset points",
        ha="left",
        fontsize=8,
        color=_MUTED,
    )
    graded = [a.estimates[r.config.id] for r in sweep.runs if a.estimates[r.config.id].n_graded]
    if graded:
        floor = min(min(e.accuracy.lower for e in graded), sel.target) - 0.04
        ax.set_ylim(max(0.0, floor), 1.01)
        costs = [e.cost_per_task.value for e in graded if e.cost_per_task.value > 0]
        if costs:
            ax.set_xlim(min(costs) / 2.2, max(costs) * 1.8)
    ax.set_xlabel("Mean cost per task (USD, log scale)", color=_INK)
    ax.set_ylabel("Accuracy", color=_INK)
    ax.yaxis.set_major_formatter(PercentFormatter(1.0, decimals=0))
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _p: f"${v:.4g}"))
    ax.grid(True, color=_GRID, linewidth=0.8)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(_AXIS)
    ax.tick_params(colors=_MUTED, labelsize=8)
    title = "Accuracy vs cost per task"
    if sweep.simulated:
        title = "SIMULATED — " + title + " (offline behavioural model, not real model results)"
    ax.set_title(title, fontsize=11, color=_INK, loc="left")
    ax.text(
        0,
        -0.16,
        f"{sweep.dataset_name}@{sweep.dataset_version} · n={len(sweep.case_ids)} cases · "
        f"sweep {sweep.id} · hollow = dominated · bars = {a.confidence:.0%} intervals",
        transform=ax.transAxes,
        fontsize=7,
        color=_MUTED,
    )
    ax.legend(loc="lower right", fontsize=8, frameon=False)
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor="white")
    return buf.getvalue()
