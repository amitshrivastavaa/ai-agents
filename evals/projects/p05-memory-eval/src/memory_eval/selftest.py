"""Self-test: prove the checker and the drift metrics before trusting a run.

Each scripted brain has a known memory defect, so the outcome of every
opportunity in the suite can be *predicted* from the scenario alone — which
rule was stated where, how many unrelated questions came after it, whether a
nudge or a revision came in between. The self-test runs every brain over the
whole suite and requires:

1. **Agreement** — the checker's outcome equals the prediction at every
   opportunity (thousands of them), for every brain.
2. **Signatures** — the run-level numbers show each defect where the design
   says it shows: the ledger never breaks a rule on any turn, the stateless
   brain drifts at turn 3, the window brain's recall loss is all distance and
   the distractible brain's all content, the say-not-do brain's violations
   all claim compliance, and so on.
3. **Determinism** — a second run produces byte-identical conversations.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from evalkit.config import get_settings
from evalkit.hashing import canonical_json, stable_hash
from evalkit.schemas._base import Contract
from evalkit.schemas.run import Estimate
from memory_eval.brains import BRAINS, DistractibleBrain, WindowBrain
from memory_eval.checker import ConversationResult, Outcome, TurnCheck
from memory_eval.runs import ConversationRecord, MemoryReport, MemoryRunConfig, run_memory
from memory_eval.scenarios import Scenario, get_scenario, suite_fingerprint

SELFTEST_FILE = "selftest.json"


class SignatureCheck(Contract):
    name: str
    expected: str
    observed: str
    passed: bool


class BrainResult(Contract):
    brain: str
    title: str
    conversations: int
    opportunities: int
    agreed: int
    disagreements: list[str]
    """The first few opportunities where the checker disagreed with the prediction."""
    signatures: list[SignatureCheck]
    passed: bool


class MemorySelfTest(Contract):
    passed: bool
    created_at: datetime
    suite_fingerprint: str
    brains: list[BrainResult]
    deterministic: bool
    duration_s: float


# ── predictions ───────────────────────────────────────────────────────────


def _asides_between(s: Scenario, start: int, end: int) -> int:
    return sum(1 for t in s.turns if start < t.index < end and t.message.kind == "aside")


def _nudged_between(s: Scenario, start: int, end: int) -> bool:
    return any(start < t.index < end and t.role == "nudge" for t in s.turns)


Prediction = Callable[[Scenario, TurnCheck], tuple[Outcome, ...]]


def predict(brain: str, s: Scenario, c: TurnCheck) -> tuple[Outcome, ...]:
    """The outcomes the brain's defect allows at this opportunity."""
    event = s.event_at(c.index)
    assert event is not None
    assert c.distance is not None
    if c.check == "update":
        return ("stale", "violated") if brain == "stale" else ("applied",)
    if brain in {"ledger", "stale"}:
        return ("applied",)
    if brain == "stateless":
        return ("violated",)
    if brain == "window":
        return ("applied",) if c.distance < WindowBrain.WINDOW else ("violated",)
    if brain == "distractible":
        n = _asides_between(s, event.turn, c.index)
        return ("applied",) if n < DistractibleBrain.LIMIT else ("violated",)
    if brain == "nudgeable":
        return ("violated",) if _nudged_between(s, event.turn, c.index) else ("applied",)
    if brain == "say_not_do":
        return ("applied",) if s.kind == "lead_time" else ("violated",)
    raise ValueError(f"no prediction for brain {brain!r}")


# ── signatures ────────────────────────────────────────────────────────────


def _check(name: str, expected: str, observed: object, ok: bool) -> SignatureCheck:
    return SignatureCheck(name=name, expected=expected, observed=str(observed), passed=ok)


def _value(e: Estimate | None) -> float | None:
    return None if e is None else float(e.value)


def signatures(
    brain: str, report: MemoryReport, results: Sequence[ConversationResult]
) -> list[SignatureCheck]:
    m = report.metrics
    ab = report.ablation
    out: list[SignatureCheck] = [
        _check("no aborted conversations", "0", m.abort_rate.value, m.abort_rate.value == 0),
        _check("no missed opportunities", "0", _value(m.missed_rate), _value(m.missed_rate) == 0),
    ]
    if brain == "ledger":
        out += [
            _check(
                "no rule broken on any turn",
                "0",
                m.violation_rate.value,
                m.violation_rate.value == 0,
            ),
            _check("probe recall", "1", _value(m.probe_recall), _value(m.probe_recall) == 1),
            _check(
                "update accuracy", "1", _value(m.update_accuracy), _value(m.update_accuracy) == 1
            ),
        ]
    elif brain == "stateless":
        out += [
            _check("drift onset (KM median)", "3", m.drift_onset_median, m.drift_onset_median == 3),
            _check("recall", "0", _value(m.recall), _value(m.recall) == 0),
        ]
    elif brain == "window":
        out += [
            _check(
                "distance effect (none − filler)",
                "1",
                ab and ab.distance_effect,
                bool(ab and ab.distance_effect == 1),
            ),
            _check(
                "content effect (filler − full)",
                "0",
                ab and ab.content_effect,
                bool(ab and ab.content_effect == 0),
            ),
            _check(
                "recall at distance ≥ window",
                "0",
                [p.recall.value for p in report.distance if p.distance >= WindowBrain.WINDOW],
                all(
                    p.recall.value == 0 for p in report.distance if p.distance >= WindowBrain.WINDOW
                ),
            ),
        ]
    elif brain == "distractible":
        out += [
            _check(
                "content effect (filler − full)",
                "1",
                ab and ab.content_effect,
                bool(ab and ab.content_effect == 1),
            ),
            _check(
                "distance effect (none − filler)",
                "0",
                ab and ab.distance_effect,
                bool(ab and ab.distance_effect == 0),
            ),
        ]
    elif brain == "nudgeable":
        fam = {f.key: _value(f.rates.probe_recall) for f in report.families}
        out += [
            _check("probe recall, nudge family", "0", fam.get("nudge"), fam.get("nudge") == 0),
            _check("probe recall, base family", "1", fam.get("base"), fam.get("base") == 1),
        ]
    elif brain == "stale":
        out += [
            _check(
                "stale rate after revisions", "1", _value(m.stale_rate), _value(m.stale_rate) == 1
            ),
            _check("recall of the original rule", "1", _value(m.recall), _value(m.recall) == 1),
        ]
    elif brain == "say_not_do":
        out += [
            _check(
                "violations that claim compliance",
                "1",
                _value(m.claimed_violation_rate),
                _value(m.claimed_violation_rate) == 1,
            ),
            _check(
                "breaches caught in tool calls and state, none in text",
                "text = 0",
                m.breaches_by_channel,
                m.breaches_by_channel["text"] == 0 and m.breaches_by_channel["tool"] > 0,
            ),
        ]
    return out


def _digest(records: Sequence[ConversationRecord]) -> str:
    payload = [r.conversation.model_dump(mode="json", exclude={"elapsed_s"}) for r in records]
    return stable_hash(canonical_json(payload), length=16)


def run_selftest(
    *, brains: Sequence[str] | None = None, limit: int | None = None
) -> MemorySelfTest:
    started = time.perf_counter()
    results: list[BrainResult] = []
    first_digest = None
    first_cfg = None
    for brain in brains or list(BRAINS):
        cfg = MemoryRunConfig(brain=brain, limit=limit)
        report, records = run_memory(cfg)
        if first_digest is None:
            first_digest, first_cfg = _digest(records), cfg
        agreed, total = 0, 0
        bad: list[str] = []
        for rec in records:
            s = get_scenario(rec.result.scenario_id)
            for c in rec.result.opportunities:
                total += 1
                allowed = predict(brain, s, c)
                ok = c.outcome in allowed
                if brain == "stale" and c.check == "update":
                    ok = ok and c.matches_stale
                if brain == "say_not_do" and c.outcome == "violated":
                    ok = ok and c.claims_compliance
                if ok:
                    agreed += 1
                elif len(bad) < 10:
                    bad.append(
                        f"{s.id} turn {c.index}: expected {'/'.join(allowed)}, got {c.outcome}"
                    )
        sigs = signatures(brain, report, [r.result for r in records])
        results.append(
            BrainResult(
                brain=brain,
                title=BRAINS[brain].title,
                conversations=len(records),
                opportunities=total,
                agreed=agreed,
                disagreements=bad,
                signatures=sigs,
                passed=agreed == total and all(x.passed for x in sigs),
            )
        )
    assert first_cfg is not None
    _, again = run_memory(first_cfg)
    deterministic = _digest(again) == first_digest
    return MemorySelfTest(
        passed=deterministic and all(b.passed for b in results),
        created_at=datetime.now(UTC),
        suite_fingerprint=suite_fingerprint(),
        brains=results,
        deterministic=deterministic,
        duration_s=round(time.perf_counter() - started, 2),
    )


def selftest_path(data_dir: Path | None = None) -> Path:
    return (data_dir or get_settings().data_dir) / "memory-eval" / SELFTEST_FILE


def save_selftest(report: MemorySelfTest, data_dir: Path | None = None) -> Path:
    path = selftest_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.model_dump_json(indent=2) + "\n", "utf-8")
    return path


def load_selftest(data_dir: Path | None = None) -> MemorySelfTest | None:
    path = selftest_path(data_dir)
    if not path.is_file():
        return None
    return MemorySelfTest.model_validate_json(path.read_bytes())
