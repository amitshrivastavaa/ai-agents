"""Instrument validation: can the study tell a flawed runtime from a sound one?

The reference loop is run twice per hypothesis, through the same probes, scoring and
decision rule as the real study:

- **flawed**: one deliberate defect switched on (``trim``, ``leak``,
  ``retry_side_effects``, ``swallow_outage``, ``no_journal``). The pre-registered test
  must call it *supported*. For H5, the duplicates must be detected.
- **clean**: the same loop with no defect. The test must *not* call it supported. For
  H5, there must be no duplicates.

All ten checks must pass. If a probe cannot see a defect we planted on purpose, its
silence about the framework means nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from evalkit.schemas import Contract
from framework_teardown.analysis import CONFIRMATORY, HypothesisTest, resume_equivalence, run_test
from framework_teardown.harness import REFERENCE, EpisodeRecord, Job
from framework_teardown.probekit.probes import get_probe
from framework_teardown.probekit.reference import run_reference
from framework_teardown.probekit.trace import Recorder

PLANTED = {
    "H1": "trim",
    "H2": "leak",
    "H3": "retry_side_effects",
    "H4": "swallow_outage",
    "H5": "no_journal",
}
PROBE_OF = {"H1": "drift", "H2": "leak", "H3": "duplicate", "H4": "outage", "H5": "resume"}


class PlantedCheck(Contract):
    hypothesis: str
    variant: Literal["flawed", "clean"]
    flaw: str | None
    expected: str
    decision: str
    passed: bool
    verdict: HypothesisTest


class SelftestReport(Contract):
    created_at: datetime
    scale: float
    passed: bool
    checks: list[PlantedCheck] = Field(default_factory=list)


def _records(
    hypothesis: str, flaws: list[str], scale: float, label_arm: str, label_env: str
) -> list[EpisodeRecord]:
    probe = get_probe(PROBE_OF[hypothesis])
    ref = probe.arm("reference")
    out: list[EpisodeRecord] = []
    for params, seed in probe.episodes(scale):
        job = Job(probe.id, "reference", dict(params), seed)
        world = probe.build(job.seed, job.params)
        rec = Recorder()
        config: dict[str, Any] = {**ref.config, "flaws": flaws}
        run_reference(world, config, rec)
        traj = rec.to_dict()
        out.append(
            EpisodeRecord(
                probe=probe.id,
                arm=label_arm,
                env=label_env,
                params=job.params,
                seed=job.seed,
                status="ok",
                score=probe.score(world.facts, Recorder.from_dict(traj)),
                trajectory_hash=traj["hash"],
            )
        )
    return out


def run_selftest(scale: float = 0.5) -> SelftestReport:
    checks: list[PlantedCheck] = []
    specs = {s.hypothesis: s for s in CONFIRMATORY}
    for h in ("H1", "H2", "H3", "H4", "H5"):
        treatment = specs[h].treatment if h in specs else "lg_checkpointer"
        control = _records(h, [], scale, "reference", REFERENCE)
        for variant, flaws in (("flawed", [PLANTED[h]]), ("clean", [])):
            env = f"selftest-{variant}"
            records = control + _records(h, flaws, scale, treatment, env)
            if h in specs:
                verdict = run_test(specs[h], records, env)
                expected = "supported" if variant == "flawed" else "not_supported"
                passed = verdict.decision == expected
                decision: str = verdict.decision
            else:
                # H5's registered rule is an equivalence margin that a self-test sample this
                # size cannot reach, so it checks the two things the rule rests on: a planted
                # duplication is detected (one-sided Fisher p < 0.05) and a clean loop has none.
                verdict = resume_equivalence(records, env)
                if variant == "flawed":
                    expected = "duplicates detected (p < 0.05)"
                    passed = verdict.p_value is not None and verdict.p_value < 0.05
                else:
                    expected = "no duplicates"
                    passed = verdict.treatment.k == 0 and verdict.treatment.n > 0
                decision = (
                    f"{verdict.treatment.k}/{verdict.treatment.n} duplicated, "
                    f"p = {verdict.p_value:.2g}"
                    if verdict.p_value is not None
                    else verdict.decision
                )
            checks.append(
                PlantedCheck(
                    hypothesis=h,
                    variant=variant,
                    flaw=flaws[0] if flaws else None,
                    expected=expected,
                    decision=decision,
                    passed=passed,
                    verdict=verdict,
                )
            )
    return SelftestReport(
        created_at=datetime.now(UTC),
        scale=scale,
        passed=all(c.passed for c in checks),
        checks=checks,
    )


def selftest_path(data_dir: Path) -> Path:
    return data_dir / "framework-teardown" / "selftest.json"


def save_selftest(report: SelftestReport, data_dir: Path) -> Path:
    path = selftest_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.model_dump_json(indent=2))
    return path


def load_selftest(data_dir: Path) -> SelftestReport | None:
    path = selftest_path(data_dir)
    return SelftestReport.model_validate_json(path.read_text()) if path.exists() else None
