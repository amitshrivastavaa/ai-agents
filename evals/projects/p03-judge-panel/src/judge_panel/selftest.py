"""Self-test: does the panel find the biases planted in its simulated judges?

The offline panel's judges are a stated behavioural model
(:data:`judge_panel.simulate.OFFLINE_PARAMS`): β favours the first-shown reply
and longer replies and is lenient, α favours its own family's replies, γ is
strict and noisy. The pipeline is never told any of this. Each check below
says what it measured, what it would catch if it failed, and passes only on
the planted truth. The live path is checked with scripted providers: no key
is needed and nothing is spent.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from disagreement_miner.labels import judge_jsonl
from evalkit.config import get_settings
from evalkit.providers.base import CompletionRequest
from evalkit.providers.fake import FakeProvider, FakeReply
from evalkit.schemas._base import Contract
from judge_panel.calibration import Isotonic, Platt, ece
from judge_panel.debias import swap_verdict
from judge_panel.reference import ReferenceSpec
from judge_panel.run import (
    PanelLabels,
    PanelRun,
    PanelRunSpec,
    RunError,
    export_jsonl,
    load_reference,
    run_panel,
)
from judge_panel.schemas import JudgeSpec, PairLabel
from judge_panel.simulate import OFFLINE_PANEL

ENRICHMENT = 2.0
"""The review queue's error rate must be at least this multiple of the rest's."""


class PanelCheck(Contract):
    name: str
    passed: bool
    detail: str
    catches: str
    seconds: float


class PanelSelfTest(Contract):
    created_at: str = ""
    passed: bool
    checks: list[PanelCheck]
    run_id: str | None = None


def _timed(name: str, catches: str, fn: Callable[[], tuple[bool, str]]) -> PanelCheck:
    t = time.perf_counter()
    try:
        ok, detail = fn()
    except Exception as exc:
        ok, detail = False, f"check raised {type(exc).__name__}: {exc}"
    return PanelCheck(
        name=name,
        passed=ok,
        detail=detail,
        catches=catches,
        seconds=round(time.perf_counter() - t, 2),
    )


# ------------------------------------------------------------------- checks


def calibrators() -> tuple[bool, str]:
    iso = Isotonic.fit([0, 1, 2, 3, 4], [0.0, 2.0, 1.0, 3.0, 4.0])
    pav_ok = [round(v, 6) for v in iso.y] == [0.0, 1.5, 1.5, 3.0, 4.0]
    gen = np.random.default_rng(0)
    conf = gen.uniform(0.55, 0.99, 4000)
    correct = gen.random(4000) < (conf - 0.25)  # overconfident by 0.25
    platt = Platt.fit(conf.tolist(), correct.tolist())
    before = ece(conf.tolist(), correct.tolist())
    after = ece(platt.predict(conf.tolist()).tolist(), correct.tolist())
    ok = pav_ok and after < before / 3
    return ok, (
        f"PAV on [0,2,1,3,4] → {[round(v, 2) for v in iso.y]}; Platt on a judge overconfident "
        f"by 0.25: ECE {before:.3f} → {after:.3f}"
    )


def position(run: PanelRun, labels: PanelLabels) -> tuple[bool, str]:
    rep = {r.judge.id: r.position for r in run.judges}
    beta, gamma = rep["sim-beta"], rep["sim-gamma"]
    if beta is None or gamma is None or beta.first_chosen is None or gamma.first_chosen is None:
        return False, "no position report"
    # Swap invariance: presenting every pair the other way round mirrors every verdict.
    mirror = {"A": "B", "B": "A", "tie": "tie", None: None}
    by: dict[tuple[str, str, str], PairLabel] = {
        (p.judge, p.pair_id, p.order): p for p in labels.pair
    }
    broken = 0
    for j, pair_id, order in list(by):
        if order != "AB":
            continue
        ab, ba = by[(j, pair_id, "AB")], by.get((j, pair_id, "BA"))
        v, _ = swap_verdict(ab, ba)
        # The same answers seen as the mirrored pair: its AB is our BA, with A and B swapped.
        w, _ = swap_verdict(
            ba.model_copy(update={"order": "AB"}) if ba else None,
            ab.model_copy(update={"order": "BA"}),
        )
        broken += mirror[v] != w
    ok = (
        beta.first_chosen.lower > 0.5
        and gamma.first_chosen.lower <= 0.5 <= gamma.first_chosen.upper
        and beta.first_chosen.value > gamma.first_chosen.value
        and run.acceptance.swap_checked_every_pair
        and broken == 0
    )
    return ok, (
        f"β chose the first-shown reply {beta.first_chosen.value:.0%} "
        f"[{beta.first_chosen.lower:.0%}, {beta.first_chosen.upper:.0%}] of decisive answers, "
        f"γ {gamma.first_chosen.value:.0%} [{gamma.first_chosen.lower:.0%}, "
        f"{gamma.first_chosen.upper:.0%}]; inconsistent pairs β {beta.inconsistent}/{beta.pairs}; "
        f"swap verdicts not mirror-invariant: {broken}"
    )


def verbosity(run: PanelRun) -> tuple[bool, str]:
    rep = {r.judge.id: r.verbosity for r in run.judges}
    beta = rep["sim-beta"]
    others_clean = all(not rep[j].corrected for j in ("sim-alpha", "sim-gamma"))
    after = beta.slope_after
    pw = run.pairwise
    ok = (
        beta.corrected
        and beta.slope is not None
        and beta.slope.lower > 0
        and after is not None
        and after.lower <= 0 <= after.upper
        and others_clean
        and beta.prefers_padded is not None
        and beta.prefers_padded.value > 0.5
        and pw is not None
        and pw.padded_preferred_debiased is not None
        and pw.padded_preferred_single_order is not None
        and pw.padded_preferred_debiased.value < pw.padded_preferred_single_order.value
    )
    assert beta.slope is not None
    assert after is not None
    assert pw is not None
    return ok, (
        f"β length slope {beta.slope.value:+.3f} [{beta.slope.lower:+.3f}, {beta.slope.upper:+.3f}]"
        f" per ln(words), corrected to {after.value:+.3f} [{after.lower:+.3f}, "
        f"{after.upper:+.3f}] on the test split; α and γ left alone: {others_clean}; β preferred "
        f"the padded copy in {beta.prefers_padded.value if beta.prefers_padded else 0:.0%} of "
        f"probes; the panel {pw.padded_preferred_single_order.value if pw.padded_preferred_single_order else 0:.0%}"  # noqa: E501
        f" single-order → {pw.padded_preferred_debiased.value if pw.padded_preferred_debiased else 0:.0%}"  # noqa: E501
        " debiased"
    )


def self_preference(run: PanelRun, labels: PanelLabels) -> tuple[bool, str]:
    rep = {r.judge.id: r for r in run.judges}
    alpha = rep["sim-alpha"]
    flagged = [j for j, r in rep.items() if r.model.self_preferring]
    family_a = {r.id for r in load_reference(run.spec).items if r.author == "A"}
    # α must sit out on every one of its own family's cells.
    leaks = sum(1 for c in labels.cells if "sim-alpha" in c.included and c.item_id in family_a)
    ok = (
        flagged == ["sim-alpha"]
        and alpha.self_preference.flagged
        and alpha.self_preference.delta is not None
        and leaks == 0
        and all(not rep[j].self_preference.flagged for j in ("sim-beta", "sim-gamma"))
    )
    d = alpha.self_preference.delta
    return ok, (
        f"flagged on the calibration split: {flagged}; α's own-family residual relative to its "
        f"peers {d.value if d else float('nan'):+.3f} [{d.lower if d else 0:+.3f}, "
        f"{d.upper if d else 0:+.3f}] on the test split; own-family cells α still decided: {leaks}"
    )


def leniency(run: PanelRun, labels: PanelLabels) -> tuple[bool, str]:
    rep = {r.judge.id: r for r in run.judges}
    resid: dict[str, float] = {}
    for jid in rep:
        vals = [
            c.calibrated[jid] - c.human_mean
            for c in labels.cells
            if c.split == "test" and jid in c.calibrated and c.human_mean is not None
        ]
        resid[jid] = float(np.mean(vals))
    ok = (
        rep["sim-beta"].leniency > 0.03
        and rep["sim-gamma"].leniency < -0.1
        and all(abs(v) < 0.05 for v in resid.values())
    )
    return ok, (
        "raw leniency (judge − mean expert, calibration split): "
        + ", ".join(f"{j} {r.leniency:+.3f}" for j, r in rep.items())
        + "; after calibration, on the test split: "
        + ", ".join(f"{j} {v:+.3f}" for j, v in resid.items())
    )


def confidence(run: PanelRun) -> tuple[bool, str]:
    rows = [
        (r.judge.id, r.confidence.ece_before, r.confidence.ece_after, r.confidence.method)
        for r in run.judges
    ]
    ok = all(b is not None and a is not None and a < b for _, b, a, _ in rows)
    return ok, "test-split ECE: " + ", ".join(
        f"{j} {b:.3f} → {a:.3f} ({m})" for j, b, a, m in rows if b is not None and a is not None
    )


def queue(run: PanelRun, labels: PanelLabels) -> tuple[bool, str]:
    q = run.queue
    flagged = {(c.item_id, c.criterion) for c in labels.cells if c.flags}
    queued = {(e.item_id, c) for e in labels.queue for c in e.criteria}
    ok = (
        q.error_rate_queued is not None
        and q.error_rate_rest is not None
        and q.error_rate_queued >= ENRICHMENT * q.error_rate_rest
        and flagged == queued
        and run.acceptance.disagreements_routed
    )
    return ok, (
        f"{q.queued_cells} cells routed; error rate there "
        f"{(q.error_rate_queued or 0):.0%} vs {(q.error_rate_rest or 0):.0%} elsewhere; "
        f"flagged cells = queued cells: {flagged == queued}"
    )


def acceptance(run: PanelRun) -> tuple[bool, str]:
    c = run.acceptance.comparison
    rows = {a.id: a for a in run.ablation}
    raw = rows["panel_raw"].kappa
    cal = rows["panel_calibrated"].kappa
    single = max(
        (
            a.kappa.panel_vs_experts.value
            for a in run.ablation
            if a.id.startswith("judge:") and a.kappa is not None
        ),
        default=float("nan"),
    )
    ok = (
        c is not None
        and run.acceptance.panel_kappa_reaches_experts
        and raw is not None
        and cal is not None
        and cal.panel_vs_experts.value >= raw.panel_vs_experts.value
        and cal.panel_vs_experts.value > single
    )
    if c is None:
        return False, "no comparison"
    return ok, (
        f"calibrated panel κ with an expert {c.panel_vs_experts.value:.3f} vs experts with each "
        f"other {c.experts_vs_experts.value:.3f} (difference {c.difference.value:+.3f} "
        f"[{c.difference.lower:+.3f}, {c.difference.upper:+.3f}]); best single judge {single:.3f}"
        f"; raw panel {raw.panel_vs_experts.value if raw else float('nan'):.3f}"
    )


def determinism(run: PanelRun) -> tuple[bool, str]:
    again, _ = asyncio.run(run_panel(run.spec))
    a = run.model_dump(mode="json", exclude={"created_at", "duration_s"})
    b = again.model_dump(mode="json", exclude={"created_at", "duration_s"})
    return a == b, f"same spec → same id ({again.id}) and identical report: {a == b}"


_SMALL = ReferenceSpec(n_base=24, quality_pairs=6, verbosity_probes=4)
_LIVE = JudgeSpec(id="live-claude", model="claude-opus-5-5", family="A", label="Live judge")


def _scripted(request: CompletionRequest) -> FakeReply:
    schema = request.response_schema or {}
    props = schema.get("properties", {})
    if "winner" in props:
        return FakeReply(
            json.dumps({"rationale": "same content", "winner": "tie", "confidence": 0.6})
        )
    body = {cid: {"rationale": "scripted", "score": 2, "confidence": 0.8} for cid in props}
    return FakeReply(json.dumps(body))


def live_guard() -> tuple[bool, str]:
    spec = PanelRunSpec(reference=_SMALL, judges=[_LIVE])
    try:
        asyncio.run(run_panel(spec))
        no_budget = False
    except RunError as exc:
        no_budget = "budget" in str(exc)
    # A $0.01 cap cannot cover one worst-case call: every call must be refused, none sent.
    fake = FakeProvider(_scripted)
    capped = spec.model_copy(update={"budget_usd": 0.01})
    refused = False
    try:
        asyncio.run(run_panel(capped, providers={_LIVE.id: fake}, skip_preflight=True))
    except RunError:
        refused = True
    ok = no_budget and refused and not fake.calls
    return ok, (
        f"live run without a budget refused: {no_budget}; with a $0.01 cap: no label produced, "
        f"{len(fake.calls)} calls sent"
    )


def live_parsing() -> tuple[bool, str]:
    replies: dict[str, Any] = {"n": 0}

    def flaky(request: CompletionRequest) -> FakeReply:
        replies["n"] += 1
        if replies["n"] % 7 == 0:
            return FakeReply("{not json")
        return _scripted(request)

    fake = FakeProvider(flaky)
    sims = [s for s in OFFLINE_PANEL if s.id != "sim-alpha"]
    # A live judge on a synthetic set must also be allowed next to simulated ones.
    spec = PanelRunSpec(reference=_SMALL, judges=[_LIVE, *sims], budget_usd=50.0)
    run, labels = asyncio.run(run_panel(spec, providers={_LIVE.id: fake}, skip_preflight=True))
    live_labels = [p for p in labels.point if p.judge == _LIVE.id]
    live_pairs = [p for p in labels.pair if p.judge == _LIVE.id]
    usage = next(u for u in run.usage if u.judge == _LIVE.id)
    malformed = [f for f in run.failures if f.kind == "malformed"]
    ok = (
        run.mode == "mixed"
        and len(live_labels) > 0
        and len(malformed) == usage.failed
        and usage.failed > 0
        and usage.calls == len(fake.calls)
        and 0 < run.spent_usd <= 50.0
        and all(p.winner == "tie" for p in live_pairs)
    )
    return ok, (
        f"{usage.calls} scripted calls → {len(live_labels)} labels, {len(live_pairs)} pair "
        f"answers, {usage.failed} malformed replies recorded as failures; spend "
        f"${run.spent_usd:.4f} within the cap"
    )


def export_roundtrip(run: PanelRun, labels: PanelLabels) -> tuple[bool, str]:
    text = export_jsonl(run, labels)
    rows, skipped = judge_jsonl(text)
    n = len(text.strip().splitlines())
    return (not skipped and len(rows) == n), (
        f"{n} JSON lines → Project 08 ingested {len(rows)}, skipped {len(skipped)}"
    )


# -------------------------------------------------------------------- runner


def run_selftest(progress: Callable[[str], None] | None = None) -> PanelSelfTest:
    started = datetime.now(UTC).isoformat()
    run, labels = asyncio.run(run_panel(PanelRunSpec(name="self-test")))
    checks: list[tuple[str, str, Callable[[], tuple[bool, str]]]] = [
        (
            "calibrators",
            "a PAV or Platt bug that would mis-state every confidence and score map",
            calibrators,
        ),
        (
            "position bias",
            "a swap check that lets order sway the verdict, or a mis-measured position rate",
            lambda: position(run, labels),
        ),
        (
            "verbosity bias",
            "a length correction that misses the long-winded judge, over-corrects "
            "the others, or leaves the slope in place",
            lambda: verbosity(run),
        ),
        (
            "self-preference",
            "a judge deciding on its own family's replies, or a false flag on "
            "a judge that only differs in strictness",
            lambda: self_preference(run, labels),
        ),
        (
            "leniency",
            "calibration that leaves a lenient or strict judge off the experts' scale",
            lambda: leniency(run, labels),
        ),
        (
            "confidence calibration",
            "stated confidence passed through uncalibrated",
            lambda: confidence(run),
        ),
        (
            "review queue",
            "disagreements that are not routed, or a queue no richer in errors than random",
            lambda: queue(run, labels),
        ),
        (
            "acceptance",
            "a panel that agrees with an expert less than experts agree with each other",
            lambda: acceptance(run),
        ),
        (
            "determinism",
            "a simulated run that changes between invocations",
            lambda: determinism(run),
        ),
        (
            "live guard",
            "a live run without a spend cap, or a cap that lets a call through",
            live_guard,
        ),
        (
            "live parsing",
            "live answers parsed wrong, or malformed replies silently dropped",
            live_parsing,
        ),
        (
            "export to Project 08",
            "exported labels that Project 08 cannot ingest",
            lambda: export_roundtrip(run, labels),
        ),
    ]
    out: list[PanelCheck] = []
    for name, catches, fn in checks:
        if progress is not None:
            progress(name)
        out.append(_timed(name, catches, fn))
    return PanelSelfTest(
        created_at=started, passed=all(c.passed for c in out), checks=out, run_id=run.id
    )


def _path(data_dir: Path | None) -> Path:
    return (data_dir or get_settings().data_dir) / "judge-panel" / "selftest.json"


def save_selftest(report: PanelSelfTest, data_dir: Path | None = None) -> Path:
    path = _path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.model_dump_json(indent=1), "utf-8")
    return path


def load_selftest(data_dir: Path | None = None) -> PanelSelfTest | None:
    path = _path(data_dir)
    return PanelSelfTest.model_validate_json(path.read_text("utf-8")) if path.is_file() else None
