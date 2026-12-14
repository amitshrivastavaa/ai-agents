"""Gate report renderers: Markdown (PR comment / job summary), JUnit XML, JSON."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Sequence

from regression_gate.compare import CaseChange, MetricComparison
from regression_gate.gate import Decision, GateReport
from regression_gate.policy import METRIC_LABELS

COMMENT_MARKER = "<!-- regression-gate:report -->"
MAX_CASE_ROWS = 40
_LEVEL_ICON = {"block": "⛔", "warn": "⚠️", "info": "ℹ️"}  # noqa: RUF001 - rendered emoji


def _pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def _pp(x: float) -> str:
    return f"{x * 100:+.1f}"


def format_p(p: float, resamples: int) -> str:
    """A p-value; a bootstrap estimate of 0 only means "below the resolution"."""
    return f"<{1 / resamples:.0e}" if p <= 0 else f"{p:.3g}"


def _rule_for(report: GateReport, metric: str) -> str:
    for r in report.policy.rules:
        if r.metric == metric:
            return f"{r.action} if drop > {r.max_drop * 100:.1f} pp"
    return "report only"


def _status(report: GateReport, metric: str) -> str:
    for reason in report.reasons:
        if reason.rule == f"metric:{metric}":
            return f"{_LEVEL_ICON[reason.level]} {reason.level}"
    return "✅ ok"


def _metric_row(report: GateReport, m: MetricComparison) -> str:
    return (
        f"| {METRIC_LABELS[m.metric]} | {_pct(m.baseline.value)} | {_pct(m.candidate.value)} "
        f"| {_pp(m.delta)} | {_pp(m.delta_lower)} to {_pp(m.delta_upper)} "
        f"| {format_p(m.p_regression, report.policy.bootstrap_resamples)} "
        f"| {m.regressions} / {m.improvements} "
        f"| {_rule_for(report, m.metric)} | {_status(report, m.metric)} |"
    )


def _flag(b: bool | None) -> str:
    return "—" if b is None else ("pass" if b else "**fail**")


def _case_rows(changes: Sequence[CaseChange]) -> list[str]:
    rows = [
        "| Case | Stratum | Verdict | Tool calls | New findings | Divergence |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for c in changes[:MAX_CASE_ROWS]:
        critical = " 🔴" if c.critical else ""
        divergence = f"`{c.divergence.kind}` @ turn {c.divergence.turn}" if c.divergence else ""
        added = ", ".join(f"`{x}`" for x in c.codes_added) or (c.error or "")
        rows.append(
            f"| `{c.case_id}`{critical} | {c.stratum} | {_flag(c.baseline_pass)} → "
            f"{_flag(c.candidate_pass)} | {_flag(c.baseline_tool_ok)} → "
            f"{_flag(c.candidate_tool_ok)} | {added} | {divergence} |"
        )
    if len(changes) > MAX_CASE_ROWS:
        rows.append(f"\n…and {len(changes) - MAX_CASE_ROWS} more (see the JSON artifact).")
    return rows


def to_markdown(report: GateReport) -> str:
    c = report.comparison
    blocked = report.decision is Decision.BLOCK
    title = "⛔ Regression gate: **BLOCKED**" if blocked else "✅ Regression gate: **PASS**"
    lines = [COMMENT_MARKER, f"## {title}", "", report.headline, ""]

    if report.reasons:
        for r in sorted(report.reasons, key=lambda r: ("block", "warn", "info").index(r.level)):
            lines.append(f"- {_LEVEL_ICON[r.level]} **{r.rule}**: {r.message}")
        lines.append("")

    lines += [
        "| Metric | Baseline | Candidate | Δ pp | 95% CI (pp) | p (worse) "
        "| Regressed / improved | Rule | Status |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        *(_metric_row(report, m) for m in c.metrics),
        "",
        f"{c.n_paired} of {c.n_cases} golden cases compared · {c.n_behavior_changed} changed "
        f"behaviour · {c.n_unreplayable} unreplayable · {c.n_errors} errored · {c.n_flaky} flaky. "
        "Δ is candidate − baseline; p is the one-sided paired test for a regression "
        "(exact McNemar for rates, bootstrap for means).",
        "",
    ]

    regressed = [x for x in c.changes if x.kind == "regressed"]
    if regressed:
        lines += [
            f"<details open><summary><b>Regressed cases ({len(regressed)})</b> "
            "— 🔴 critical</summary>",
            "",
            *_case_rows(regressed),
            "",
            "</details>",
            "",
        ]
    other = [x for x in c.changes if x.kind != "regressed"]
    if other:
        lines += [
            f"<details><summary>Other changed cases ({len(other)})</summary>",
            "",
            *_case_rows(other),
            "",
            "</details>",
            "",
        ]
    if c.drift:
        lines += [
            "<details><summary>Replay drift</summary>",
            "",
            "| Kind | Cases | Packs | Meaning | Example |",
            "| --- | --- | --- | --- | --- |",
        ]
        for d in c.drift:
            packs = ", ".join(f"{k} {v}" for k, v in d.packs.items())
            lines.append(
                f"| `{d.kind}` | {d.cases} | {packs} | {d.explanation} | "
                f"{d.examples[0] if d.examples else ''} |"
            )
        lines += ["", "</details>", ""]
    moved = [s for s in c.strata if s.regressions or abs(s.delta) > 1e-9]
    if moved:
        lines += [
            "<details><summary>Tool-call accuracy by stratum</summary>",
            "",
            "| Stratum | n | Baseline | Candidate | Δ pp |",
            "| --- | --- | --- | --- | --- |",
            *(
                f"| {s.stratum} | {s.n} | {_pct(s.baseline)} | {_pct(s.candidate)} "
                f"| {_pp(s.delta)} |"
                for s in moved
            ),
            "",
            "</details>",
            "",
        ]
    versions = ", ".join(
        f"{k} `{c.baseline_agent_versions.get(k, '?')}` → `{v}`"
        for k, v in sorted(c.candidate_agent_versions.items())
    )
    lines += [
        "<sub>",
        f"Golden `{report.golden.name}` ({report.golden.fingerprint}, {report.golden.n_cases} "
        f"cases from `{report.golden.driver}`, suite {report.golden.suite}) · agents {versions} "
        f"· check `{report.check_id}` · reproduce with `uv run regression-gate check`.",
        "</sub>",
        "",
    ]
    return "\n".join(lines)


def to_junit(report: GateReport) -> str:
    """Two suites: one testcase per gate rule, one per golden case that changed outcome."""
    c = report.comparison
    root = ET.Element("testsuites", name="regression-gate")

    rules = ET.SubElement(root, "testsuite", name="regression-gate.rules")
    blocking = [r for r in report.reasons if r.level == "block"]
    rule_ids = [f"metric:{r.metric}" for r in report.policy.rules] + [
        "critical_regression",
        "coverage",
        "min_paired",
    ]
    rule_ids += sorted({r.rule for r in report.reasons} - set(rule_ids))
    for rule in rule_ids:
        case = ET.SubElement(rules, "testcase", classname="regression-gate.rules", name=rule)
        for reason in report.reasons:
            if reason.rule != rule:
                continue
            if reason.level == "block":
                failure = ET.SubElement(case, "failure", message=reason.message, type="blocked")
                failure.text = reason.message
            else:
                ET.SubElement(case, "system-out").text = f"[{reason.level}] {reason.message}"
    rules.set("tests", str(len(rule_ids)))
    rules.set("failures", str(len({r.rule for r in blocking})))

    cases = ET.SubElement(root, "testsuite", name="regression-gate.cases")
    changed = [x for x in c.changes if x.kind in ("regressed", "unreplayable")]
    for x in changed:
        case = ET.SubElement(cases, "testcase", classname=f"golden.{x.pack}", name=x.case_id)
        message = (
            f"{x.kind}: verdict {_flag(x.baseline_pass)} → {_flag(x.candidate_pass)}, tool calls "
            f"{_flag(x.baseline_tool_ok)} → {_flag(x.candidate_tool_ok)}"
        ).replace("**", "")
        detail = ", ".join(x.codes_added) or (x.error or "")
        if x.divergence:
            detail += f" (divergence {x.divergence.kind} at turn {x.divergence.turn})"
        ET.SubElement(case, "failure", message=message, type=x.kind).text = detail
    cases.set("tests", str(len(changed)))
    cases.set("failures", str(len(changed)))

    root.set("tests", str(len(rule_ids) + len(changed)))
    root.set("failures", str(int(rules.get("failures", "0")) + len(changed)))
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def to_text(report: GateReport) -> str:
    """Compact terminal rendering."""
    c = report.comparison
    lines = [report.headline, ""]
    for m in c.metrics:
        lines.append(
            f"  {METRIC_LABELS[m.metric]:<22} {_pct(m.baseline.value):>7} → "
            f"{_pct(m.candidate.value):>7}  Δ {_pp(m.delta):>6} pp  "
            f"[{_pp(m.delta_lower)}, {_pp(m.delta_upper)}]  "
            f"p={format_p(m.p_regression, report.policy.bootstrap_resamples)}  "
            f"-{m.regressions}/+{m.improvements}"
        )
    lines.append("")
    for r in report.reasons:
        lines.append(f"  [{r.level}] {r.rule}: {r.message}")
    lines.append(
        f"\n  compared {c.n_paired}/{c.n_cases} · behaviour changed {c.n_behavior_changed} · "
        f"unreplayable {c.n_unreplayable} · errors {c.n_errors} · check {report.check_id}"
    )
    return "\n".join(lines)
