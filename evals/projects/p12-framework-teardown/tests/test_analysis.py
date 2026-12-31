"""The pre-registered decision rules on synthetic episode records."""

from __future__ import annotations

from typing import Any

from framework_teardown.analysis import (
    CONFIRMATORY,
    EQUIVALENCE_BOUND,
    analyse,
    drift_curves,
    resume_equivalence,
    run_test,
    summarise_cells,
)
from framework_teardown.harness import REFERENCE, EpisodeRecord

SPECS = {s.hypothesis: s for s in CONFIRMATORY}


def rec(
    probe: str,
    arm: str,
    env: str,
    score: dict[str, Any],
    seed: int = 1_000_000,
    params: dict[str, Any] | None = None,
    status: str = "ok",
    error: str | None = None,
) -> EpisodeRecord:
    return EpisodeRecord(
        probe=probe,
        arm=arm,
        env=env,
        params=params or {},
        seed=seed,
        status=status,
        score=score if status == "ok" else {},
        error=error,
    )  # type: ignore[arg-type]


def batch(
    probe: str,
    arm: str,
    env: str,
    key: str,
    hits: int,
    n: int,
    params: dict[str, Any] | None = None,
) -> list[EpisodeRecord]:
    return [
        rec(probe, arm, env, {key: i < hits}, seed=1_000_000 + i, params=params) for i in range(n)
    ]


def test_h2_supported_needs_significance_and_threshold() -> None:
    spec = SPECS["H2"]
    strong = batch("leak", "lg_toolretry", "1.7.1", "canary_leaked", 40, 60) + batch(
        "leak", "reference", REFERENCE, "canary_leaked", 0, 60
    )
    t = run_test(spec, strong, "1.7.1")
    assert t.decision == "supported"
    assert t.p_value is not None
    assert t.p_value < 1e-10
    assert t.difference is not None
    assert t.difference.lower > 0.5
    # significant but below the 0.20 rate threshold
    weak = batch("leak", "lg_toolretry", "1.7.1", "canary_leaked", 11, 60) + batch(
        "leak", "reference", REFERENCE, "canary_leaked", 0, 60
    )
    t2 = run_test(spec, weak, "1.7.1")
    assert t2.p_value is not None
    assert t2.p_value < 0.05
    assert t2.threshold_met is False
    assert t2.decision == "not_supported"


def test_h1_is_a_lower_is_worse_test_on_long_runs_only() -> None:
    spec = SPECS["H1"]
    long_ = {"length": 200, "shape": "autonomous"}
    short = {"length": 25, "shape": "autonomous"}
    records = (
        batch("drift", "lg_default", "1.7.1", "constraint_retained", 0, 30, long_)
        + batch("drift", "lg_default", "1.7.1", "constraint_retained", 30, 30, short)
        + batch("drift", "reference", REFERENCE, "constraint_retained", 30, 30, long_)
        + batch("drift", "reference", REFERENCE, "constraint_retained", 30, 30, short)
    )
    t = run_test(spec, records, "1.7.1")
    assert t.treatment.n == 30
    assert t.treatment.k == 0
    assert t.decision == "supported"


def test_missing_middleware_is_not_applicable_never_a_pass() -> None:
    spec = SPECS["H4"]
    records = [
        rec(
            "outage",
            "lg_fallback_outer",
            "1.0.0",
            {},
            status="not_applicable",
            error="not in this version: ModelRetryMiddleware",
            params={"k": 3},
        )
    ]
    records += batch("outage", "reference", REFERENCE, "silent_failure", 0, 10, {"k": 3})
    t = run_test(spec, records, "1.0.0")
    assert t.decision == "not_applicable"
    assert "ModelRetryMiddleware" in t.note
    assert t.p_value is None


def test_broken_environment_is_a_harness_error() -> None:
    spec = SPECS["H2"]
    records = [
        rec(
            "leak",
            "lg_toolretry",
            "1.2.0",
            {},
            status="harness_error",
            error="worker exited 1: ImportError",
        )
    ]
    records += batch("leak", "reference", REFERENCE, "canary_leaked", 0, 5)
    assert run_test(spec, records, "1.2.0").decision == "harness_error"


def test_h5_registered_margin_and_its_note() -> None:
    zero60 = batch("resume", "lg_checkpointer", "1.7.1", "duplicated", 0, 60) + batch(
        "resume", "reference", REFERENCE, "duplicated", 0, 60
    )
    t = resume_equivalence(zero60, "1.7.1")
    assert t.decision == "equivalence_not_shown"  # 0/60 -> upper bound 0.0602 > 0.06
    assert "cannot be met" in t.note
    assert t.treatment.upper is not None
    assert t.treatment.upper > EQUIVALENCE_BOUND
    zero70 = batch("resume", "lg_checkpointer", "1.7.1", "duplicated", 0, 70) + batch(
        "resume", "reference", REFERENCE, "duplicated", 0, 60
    )
    assert resume_equivalence(zero70, "1.7.1").decision == "equivalence_shown"
    some = batch("resume", "lg_checkpointer", "1.7.1", "duplicated", 5, 60) + batch(
        "resume", "reference", REFERENCE, "duplicated", 0, 60
    )
    t3 = resume_equivalence(some, "1.7.1")
    assert t3.decision == "equivalence_not_shown"
    assert t3.note == ""


def test_analyse_holm_adjusts_the_four_confirmatory_tests() -> None:
    records: list[EpisodeRecord] = []
    for h, probe, arm, key, params in (
        (
            "H1",
            "drift",
            "lg_default",
            "constraint_retained",
            {"length": 100, "shape": "autonomous"},
        ),
        ("H2", "leak", "lg_toolretry", "canary_leaked", {}),
        ("H3", "duplicate", "lg_toolretry", "duplicated", {"p": 0.3}),
        ("H4", "outage", "lg_fallback_outer", "silent_failure", {"k": 3}),
    ):
        bad = 0 if h == "H1" else 30
        good = 30 if h == "H1" else 0
        records += batch(probe, arm, "1.7.1", key, bad, 30, params)
        records += batch(probe, "reference", REFERENCE, key, good, 30, params)
    a = analyse(records, ["1.7.1"])
    assert a.primary_env == "1.7.1"
    assert a.supported == ["H1", "H2", "H3", "H4"]
    for h in a.hypotheses[:4]:
        assert h.primary.p_holm is not None
        assert h.primary.p_value is not None
        assert h.primary.p_holm >= h.primary.p_value
        assert len(h.blocks) == 3
        assert sum(b.treatment.n for b in h.blocks) == 30
    assert a.hypotheses[4].id == "H5"
    assert a.hypotheses[4].primary.decision == "not_applicable"


def test_cells_sort_numerically_and_drift_slope() -> None:
    records = []
    for length, hits in ((25, 30), (50, 30), (100, 0), (200, 0)):
        records += batch(
            "drift",
            "lg_default",
            "1.7.1",
            "constraint_retained",
            hits,
            30,
            {"length": length, "shape": "autonomous"},
        )
    cells = summarise_cells(records)
    assert [c.params["length"] for c in cells] == [25, 50, 100, 200]
    (curve,) = drift_curves(records, resamples=200)
    assert curve.slope is not None
    assert curve.slope.value < -0.3
    assert [p.retained.value for p in curve.points] == [1.0, 1.0, 0.0, 0.0]
