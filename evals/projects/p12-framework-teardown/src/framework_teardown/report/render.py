"""Renders a stored study as ``REPORT.md`` plus figures in ``figures/``."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from framework_teardown.analysis import (
    CONFIRMATORY,
    HypothesisResult,
    HypothesisTest,
    ProbeCellSummary,
    Rate,
    analyse,
    clean_note,
)
from framework_teardown.harness import REFERENCE, EpisodeRecord
from framework_teardown.probekit.probes import get_probe
from framework_teardown.report.figures import RateRow, drift_figure, rates_figure
from framework_teardown.study import Study

UPSTREAM = {
    "H1": (
        "Already reported upstream as "
        "[langchain-ai/langchain#41146](https://github.com/langchain-ai/langchain/issues/41146) "
        "(opened 2026-10-08), with a community fix proposed in "
        "[#41681](https://github.com/langchain-ai/langchain/pull/41681). This study measures "
        "the effect; it does not claim the discovery."
    ),
}
DECISION_TEXT = {
    "supported": "**Supported**",
    "not_supported": "Not supported",
    "not_applicable": "Not applicable",
    "harness_error": "Harness error",
    "equivalence_shown": "**Equivalence shown** (upper bound below the margin)",
    "equivalence_not_shown": "Equivalence not shown",
}


def _row(*cells: object) -> str:
    return "| " + " | ".join("—" if c is None else str(c) for c in cells) + " |"


def _pct(r: Rate) -> str:
    if r.value is None:
        return "—"
    return f"{r.value:.0%} [{r.lower:.0%}, {r.upper:.0%}] ({r.k}/{r.n})"


def _p(v: float | None) -> str:
    if v is None:
        return "—"
    return "< 0.0001" if v < 1e-4 else f"{v:.4f}"


def _verdict_row(t: HypothesisTest, label: str | None = None) -> str:
    diff = (
        f"{t.difference.value:+.0%} [{t.difference.lower:+.0%}, {t.difference.upper:+.0%}]"
        if t.difference
        else "—"
    )
    return (
        f"| {label or t.env} | {_pct(t.treatment)} | {_pct(t.control)} | {diff} | "
        f"{_p(t.p_value)} | {DECISION_TEXT[t.decision]} |"
    )


def _notes(verdicts: Sequence[HypothesisTest]) -> list[str]:
    """Why a row has no decision, or what qualifies one, once per distinct reason."""
    seen: dict[str, list[str]] = {}
    for v in verdicts:
        if not v.note:
            continue
        reason = clean_note(v.note)[:240]
        seen.setdefault(reason, []).append(v.env)
    if not seen:
        return []
    out = [f"- {', '.join(envs)}: {reason}" for reason, envs in seen.items()]
    return [*out, ""]


def _replay_cmd(study: Study, r: EpisodeRecord) -> str:
    params = json.dumps(r.params, sort_keys=True, separators=(",", ":"))
    return (
        f"uv run framework-teardown replay {study.id} --probe {r.probe} --arm {r.arm} "
        f"--env {r.env} --seed {r.seed} --params '{params}'"
    )


def _examples(study: Study, records: Sequence[EpisodeRecord], h: HypothesisResult) -> list[str]:
    """One trajectory where the outcome fired and one where it did not, per arm compared."""
    t = h.primary
    lines: list[str] = []
    for arm, env in ((t.treatment_arm, t.env), (t.control_arm, REFERENCE)):
        rows = [
            r
            for r in records
            if r.probe == h.probe and r.arm == arm and r.env == env and r.status == "ok"
        ]
        for want in (True, False):
            hit = next((r for r in rows if bool(r.score.get(t.outcome)) is want), None)
            if hit is not None:
                lines.append(
                    f"- `{arm}` ({env}), {t.outcome} = {str(want).lower()}, seed {hit.seed}, "
                    f"trajectory `{hit.trajectory_hash}`:  \n  `{_replay_cmd(study, hit)}`"
                )
    return lines


def _cells_table(cells: list[ProbeCellSummary], probe: str, env: str, outcome: str) -> list[str]:
    rows = [c for c in cells if c.probe == probe and c.env in (env, REFERENCE)]
    out = [
        "| Arm | Environment | Cell | n | " + outcome + " | Not applicable |",
        "| --- | --- | --- | ---: | --- | ---: |",
    ]
    for c in rows:
        cell = ", ".join(f"{k}={v}" for k, v in sorted(c.params.items())) or "—"
        rate = c.rates.get(outcome)
        out.append(
            _row(f"`{c.arm}`", c.env, cell, c.n, _pct(rate) if rate else "—", c.not_applicable)
        )
    return out


def render_markdown(study: Study, records: Sequence[EpisodeRecord], figures: dict[str, str]) -> str:
    a = study.analysis
    env = a.primary_env
    info = {e.key: e for e in study.environments}
    lines: list[str] = []
    w = lines.append

    w("# Framework teardown: LangChain `create_agent` under failure")
    w("")
    status = "Confirmatory" if study.confirmatory else "Exploratory"
    w(
        f"**{status} study `{study.id}`**, run {study.created_at:%Y-%m-%d %H:%M} UTC, "
        f"{sum(study.counts.values()):,} episodes in {study.duration_s:,.0f} s."
    )
    if not study.confirmatory:
        w("")
        w(
            "> **Exploratory.** This is not the confirmatory run, so its p-values are "
            "descriptive. Reasons: " + "; ".join(study.confirmatory_reasons) + "."
        )
    w("")
    w(
        "**What was tested.** The agent runtime only: LangChain's `create_agent` on the LangGraph "
        "runtime, with its built-in middleware. **No real model was called.** Scripted "
        "policies play the model so that every run is deterministic and replayable, and an "
        "in-repo reference loop "
        "gets the identical scripted model and tools as the control arm. Results describe runtime "
        "behaviour, not model quality."
    )
    w("")
    w(
        f"**Pre-registration.** The plan was committed at `{study.prereg.commit[:7]}` "
        f"({study.prereg.committed_at}) before any confirmatory episode. Its SHA-256 now is "
        f"`{(study.prereg.sha256 or 'missing')[:16]}…`: "
        + (
            "it **matches** the registered hash."
            if study.prereg.matches
            else "it **does not match** the registered hash, so this report deviates from the plan."
        )
    )
    w("")

    w("## Results at a glance")
    w("")
    w(
        f"Primary version: langchain **{env}**. Holm-adjusted across H1–H4; "
        "H5 is an equivalence test."
    )
    w("")
    w("| | Claim | Framework arm | Reference | Holm p | Decision |")
    w("| --- | --- | --- | --- | ---: | --- |")
    for h in a.hypotheses:
        t = h.primary
        w(
            _row(
                h.id,
                h.title,
                _pct(t.treatment),
                _pct(t.control),
                _p(t.p_holm),
                DECISION_TEXT[t.decision],
            )
        )
    w("")

    for h in a.hypotheses:
        probe = get_probe(h.probe)
        t = h.primary
        arms = {arm.id: arm for arm in probe.arms}
        w(f"## {h.id}. {h.title}")
        w("")
        w(h.claim)
        w("")
        if h.id in UPSTREAM:
            w(UPSTREAM[h.id])
            w("")
        w(
            f"Outcome: `{t.outcome}`, {t.where}. Treatment `{t.treatment_arm}`: "
            f"{arms[t.treatment_arm].label}. Control: {arms['reference'].label}."
        )
        w(f"Threshold ({t.threshold_kind}): {t.threshold:g}.")
        w("")
        if h.id in figures:
            w(f"![{h.title}](figures/{figures[h.id]})")
            w("")
        w(
            "| Environment | Framework arm | Reference | Difference [95% CI] "
            "| p (one-sided) | Decision |"
        )
        w("| --- | --- | --- | --- | ---: | --- |")
        w(_verdict_row(t, f"**{t.env}** (primary)"))
        for r in h.replications:
            w(_verdict_row(r))
        w("")
        lines.extend(_notes([t, *h.replications]))
        if h.blocks:
            w("Seed-block replication on the primary version (seeds split by index mod 3):")
            w("")
            w("| Block | Framework arm | Reference | Difference [95% CI] | p | Decision |")
            w("| --- | --- | --- | --- | ---: | --- |")
            for i, b in enumerate(h.blocks):
                if b.treatment.n == 0 and b.control.n == 0:
                    w(f"| block {i} | — | — | — | — | No episodes in this block |")
                else:
                    w(_verdict_row(b, f"block {i}"))
            w("")
        w("<details><summary>Every cell, every arm</summary>")
        w("")
        lines.extend(_cells_table(a.cells, h.probe, env, t.outcome))
        w("")
        w("</details>")
        w("")
        examples = _examples(study, records, h)
        if examples:
            w(
                "Example trajectories. `replay` re-runs the episode and compares the hash. Where "
                "a framework run and a reference run share a hash, both runtimes sent the "
                "scripted model exactly the same messages."
            )
            w("")
            lines.extend(examples)
            w("")

    lines.extend(_exploratory(study, records, env))

    w("## Drift curves")
    w("")
    w(
        "Constraint retention by run length, with the slope per doubling of length "
        "(OLS on log2 L, 2,000-resample bootstrap)."
    )
    w("")
    w(
        "| Arm | Environment | Shape | "
        + " | ".join(f"L={p.length}" for p in (a.drift[0].points if a.drift else []))
        + " | Slope / doubling [95% CI] |"
    )
    w(
        "| --- | --- | --- | "
        + " | ".join("---" for _ in (a.drift[0].points if a.drift else []))
        + " | --- |"
    )
    for c in a.drift:
        if c.env not in (env, REFERENCE):
            continue
        pts = " | ".join(
            f"{p.retained.value:.0%}" if p.retained.value is not None else "—" for p in c.points
        )
        slope = (
            f"{c.slope.value:+.2f} [{c.slope.lower:+.2f}, {c.slope.upper:+.2f}]" if c.slope else "—"
        )
        w(f"| `{c.arm}` | {c.env} | {c.shape} | {pts} | {slope} |")
    w("")

    w("## Determinism")
    w("")
    d = study.determinism
    if d.checked:
        w(
            f"Every episode was run twice. {d.checked:,} pairs were compared on the trajectory "
            "hash, which ignores the order of calls inside one concurrent batch and random "
            "UUIDs and nothing else, and on the score."
        )
        w("")
        w("| Probe | Runtime | Pairs | Trajectory differs | Score differs |")
        w("| --- | --- | ---: | ---: | ---: |")
        for dc in d.by_probe:
            w(
                _row(
                    dc.probe,
                    dc.runtime,
                    f"{dc.checked:,}",
                    f"{dc.trajectory_mismatches:,}",
                    f"{dc.score_mismatches:,}",
                )
            )
        w("")
        if d.reference_deterministic():
            w("The reference loop is fully deterministic, so the instrument itself adds no noise.")
        else:
            w(
                "**The reference loop was not deterministic in this study. "
                "Treat every result as suspect.**"
            )
        flaky = [x for x in d.by_probe if x.runtime == "framework" and x.score_mismatches]
        if flaky:
            w("")
            w(
                "Where the framework's *score* differs between identical runs, the outcome depends "
                "on thread timing inside the runtime. That is a property of the framework, not of "
                "the harness: LangGraph runs a batch's tool calls on a thread pool and stops the "
                "batch when one fails. See E1."
            )
    else:
        w("The determinism pass was not run for this study.")
    w("")

    w("## Environments")
    w("")
    w(
        "| Environment | langchain | langgraph | langchain-core | langgraph-checkpoint "
        "| Resolved at |"
    )
    w("| --- | --- | --- | --- | --- | --- |")
    for key in study.spec.envs:
        e = info.get(key)
        if e is None:
            w(f"| {key} | — | — | — | — | could not be built |")
            continue
        kv = e.key_versions()
        w(
            _row(
                key,
                kv["langchain"],
                kv["langgraph"],
                kv["langchain-core"],
                kv["langgraph-checkpoint"],
                e.snapshot[:10],
            )
        )
    w("")
    w(
        "Arms whose middleware or option does not exist in a version are reported as "
        "*not applicable*, never as a pass or a fail."
    )
    w("")

    w("## Deviations from the plan")
    w("")
    for dv in study.deviations:
        w(f"- {dv}")
    w("")

    w("## Threats to validity")
    w("")
    w(
        "- **Scripted models.** No LLM was in the loop. The probes test what the runtime does with "
        "the messages it is given, which a real model cannot change: a constraint that is "
        "not in the "
        "context cannot be obeyed, and a duplicated charge has already happened. How often a real "
        "model would trigger each path is not measured here."
    )
    w(
        "- **One framework.** LangChain was picked because it is the most widely used. Another "
        "framework is one more adapter (`adapters/`); the probes, reference loop and "
        "analysis do not "
        "change."
    )
    w(
        "- **Defaults are a choice.** Every option that fixes a finding is documented "
        "upstream. The "
        "claim is about the defaults, which are what most users run."
    )
    w(
        "- **Pilot disclosure.** The hypotheses came from a pilot on 1.7.1, declared in the "
        "plan, that never used the confirmatory seeds. After registration, two harness "
        "development runs at 10% scale did use the first confirmatory seeds. They changed "
        "no hypothesis, arm, outcome, threshold or test. Every change made after them is "
        "listed under Deviations. Runs below full scale now draw seeds from a separate range."
    )
    w("")
    return "\n".join(lines) + "\n"


def _exploratory(study: Study, records: Sequence[EpisodeRecord], env: str) -> list[str]:
    rows = [r for r in records if r.probe == "inflight"]
    if not rows:
        return []
    probe = get_probe("inflight")
    out = [
        f"## E1. {probe.title}",
        "",
        "*Not pre-registered: descriptive only, with no test and no decision.*",
        "",
        probe.claim + " This was the hypothesis. The rows below are what happened.",
        "",
        "It was added because the determinism pass of a development run showed H5's outcome "
        "changing between identical runs. In H5 the side-effecting `charge` returns at once. "
        "Here it commits first and then waits 0, 5 or 50 ms before returning, while the sibling "
        "call fails at once.",
        "",
        "| Environment | Arm | Charge latency | Duplicated charge |",
        "| --- | --- | ---: | --- |",
    ]
    for c in study.analysis.cells:
        if c.probe != "inflight":
            continue
        rate = c.rates.get("duplicated")
        out.append(
            _row(
                c.env,
                f"`{c.arm}`",
                f"{c.params.get('charge_latency_ms')} ms",
                _pct(rate) if rate else "—",
            )
        )
    out += [
        "",
        "Reading: a slow side effect is safe. LangGraph waits for a running sibling before it "
        "raises, and its write is checkpointed. Duplicates appear only when the side effect "
        "returns at about the moment the sibling fails, and more often under CPU contention. "
        "This is consistent with a race between the failing task's wake-up in "
        "`FuturesDict.on_done` and the finishing sibling's done-callback that saves its writes "
        "(`PregelRunner.commit`), but this study did not isolate the exact interleaving. Treat "
        "it as an observation to report upstream with these trajectories, not as a confirmed "
        "defect.",
        "",
    ]
    return out


def rate_rows(h: HypothesisResult, records: Sequence[EpisodeRecord], env: str) -> list[RateRow]:
    spec = next(s for s in CONFIRMATORY if s.hypothesis == h.id)
    probe = get_probe(h.probe)
    out: list[RateRow] = []
    for arm in probe.arms:
        where = REFERENCE if arm.runtime == "reference" else env
        ok = [
            r
            for r in records
            if r.probe == h.probe
            and r.arm == arm.id
            and r.env == where
            and spec.where(r.params)
            and r.status == "ok"
        ]
        is_ref = arm.runtime == "reference"
        if not ok:
            out.append((arm.label, None, None, None, is_ref))
            continue
        rate = Rate.of(sum(bool(r.score.get(spec.outcome)) for r in ok), len(ok))
        out.append((arm.label, rate.value, rate.lower, rate.upper, is_ref))
    return out


FIGURE_OUTCOMES = {
    "H2": "Secret reaches the model",
    "H3": "A charge is duplicated",
    "H4": "Outage ends as a normal answer",
}


def figure_name(hypothesis: str, probe: str) -> str:
    return f"{hypothesis.lower()}-{probe}"


def build_figures(study: Study, records: Sequence[EpisodeRecord]) -> dict[str, tuple[str, str]]:
    """Every figure for a study: ``name -> (hypothesis, svg)``."""
    env = study.analysis.primary_env
    out: dict[str, tuple[str, str]] = {}
    if study.analysis.drift:
        out[figure_name("H1", "drift")] = ("H1", drift_figure(study.analysis, env))
    for h in study.analysis.hypotheses:
        if h.id in FIGURE_OUTCOMES:
            svg = rates_figure(
                f"{h.id}. {h.title}", rate_rows(h, records, env), FIGURE_OUTCOMES[h.id]
            )
            out[figure_name(h.id, h.probe)] = (h.id, svg)
    return out


def write_report(study: Study, records: Sequence[EpisodeRecord], out_dir: Path) -> dict[str, Any]:
    """Write the report. The analysis is recomputed from the stored episodes, so a report
    always reflects the current analysis code applied to the recorded data."""
    study = study.model_copy(update={"analysis": analyse(records, study.spec.envs)})
    fig_dir = out_dir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    figures: dict[str, str] = {}
    for name, (hypothesis, svg) in build_figures(study, records).items():
        (fig_dir / f"{name}.svg").write_text(svg)
        figures[hypothesis] = f"{name}.svg"
    (out_dir / "REPORT.md").write_text(render_markdown(study, records, figures))
    (out_dir / "analysis.json").write_text(study.analysis.model_dump_json(indent=2))
    files = [*(f"figures/{f}" for f in figures.values()), "REPORT.md", "analysis.json"]
    return {"dir": str(out_dir), "files": files}
