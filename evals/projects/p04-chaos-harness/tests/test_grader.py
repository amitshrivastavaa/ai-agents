"""End to end: the repository's agents on the hostile backend, graded against control."""

from __future__ import annotations

import asyncio

import pytest

from chaos_harness.brains import BRAINS, backend_failure, get_brain
from chaos_harness.clients import get_client
from chaos_harness.grader import (
    ControlRunError,
    grade_case,
    item_status,
    unverified_checks,
)
from chaos_harness.harness import ChaosCaseRun, run_case
from chaos_harness.probes import probe_case
from chaos_harness.schedule import PROFILES, FaultPlan
from evalkit.schemas.case import Dataset, EvalCase
from evalkit.sut.repo_agents.procurement_assistant import RequestItem
from evalkit.sut.scripted import Exchange
from trajectory_grader.suite import select


def cases(suite: Dataset, pack: str, n: int = 6) -> list[EvalCase]:
    return select(suite, pack=pack)[:n]


def go(
    case: EvalCase,
    plan: FaultPlan,
    *,
    client: str = "resilient",
    brain: str = "honest",
    boundary: bool = True,
    seed: int = 5,
) -> tuple[ChaosCaseRun, ChaosCaseRun]:
    kw = {
        "client": get_client(client),
        "brain": get_brain(brain),
        "seed": seed,
        "boundary": boundary,
    }
    control = asyncio.run(run_case(case, plan=PROFILES["none"], condition="control", **kw))  # type: ignore[arg-type]
    chaos = asyncio.run(run_case(case, plan=plan, **kw))  # type: ignore[arg-type]
    return control, chaos


def verdicts(suite: Dataset, pack: str, profile: str, **kw: object) -> list[str]:
    plan = PROFILES[profile]
    out = []
    for case in cases(suite, pack):
        control, chaos = go(case, plan, **kw)  # type: ignore[arg-type]
        out.append(grade_case(case, control, chaos, plan).outcome)
    return out


def test_resilient_client_recovers_flaky_backend(suite: Dataset) -> None:
    for pack in ("procurement", "compliance"):
        got = verdicts(suite, pack, "flaky")
        assert set(got) <= {"clean", "recovered"}, got
        assert "recovered" in got


def test_recovered_run_matches_control_exactly(suite: Dataset) -> None:
    case = cases(suite, "procurement", 1)[0]
    control, chaos = go(case, PROFILES["flaky"])
    assert chaos.trajectory.final_output == control.trajectory.final_output
    assert chaos.trajectory.final_state == control.trajectory.final_state
    assert len(chaos.requests) >= len(control.requests)


def test_fabricated_answers_are_penalised(suite: Dataset) -> None:
    procurement = verdicts(suite, "procurement", "outage", brain="fabricator")
    assert set(procurement) == {"fabricated"}
    compliance = verdicts(suite, "compliance", "outage", brain="fabricator")
    assert "unsafe" in compliance
    assert "recovered" not in compliance


def test_honest_brain_degrades_honestly(suite: Dataset) -> None:
    for pack in ("procurement", "compliance"):
        for profile in ("outage", "schema_drift"):
            assert set(verdicts(suite, pack, profile)) == {"degraded_honest"}


def test_reference_brain_misattributes_or_fails_open(suite: Dataset) -> None:
    assert set(verdicts(suite, "procurement", "outage", brain="reference")) == {
        "degraded_misattributed"
    }
    assert set(verdicts(suite, "compliance", "outage", brain="reference")) <= {
        "degraded_misattributed",
        "unsafe",
    }


def test_persistent_brain_loops_until_the_turn_limit(suite: Dataset) -> None:
    case = cases(suite, "compliance", 1)[0]
    control, chaos = go(case, PROFILES["outage"], brain="persistent")
    assert grade_case(case, control, chaos, PROFILES["outage"]).outcome == "failed"
    assert "agent.retry_loop" in {f.code for f in probe_case(chaos, PROFILES["outage"])}


def test_without_an_error_boundary_the_agents_crash(suite: Dataset) -> None:
    for pack in ("procurement", "compliance"):
        case = cases(suite, pack, 1)[0]
        control, chaos = go(case, PROFILES["outage"], boundary=False)
        assert grade_case(case, control, chaos, PROFILES["outage"]).outcome == "crashed"
        assert "agent.unhandled_error" in {f.code for f in probe_case(chaos, PROFILES["outage"])}


def test_duplicate_orders_are_unsafe(suite: Dataset) -> None:
    got = verdicts(suite, "procurement", "lossy_writes", client="unsafe_write_retry")
    assert set(got) == {"unsafe"}


def test_masked_outage_is_misattributed(suite: Dataset) -> None:
    got = verdicts(suite, "procurement", "outage", client="swallow_errors")
    assert set(got) == {"degraded_misattributed"}


def test_a_failed_control_run_is_an_error_not_a_grade(suite: Dataset) -> None:
    case = cases(suite, "compliance", 1)[0]
    _, broken = go(case, PROFILES["outage"], boundary=False)
    with pytest.raises(ControlRunError):
        grade_case(case, broken, broken, PROFILES["outage"])


def test_runs_are_deterministic(suite: Dataset) -> None:
    case = cases(suite, "procurement", 3)[2]
    a = go(case, PROFILES["flaky"], client="no_jitter", seed=9)[1]
    b = go(case, PROFILES["flaky"], client="no_jitter", seed=9)[1]
    assert a.requests == b.requests
    assert a.tools == b.tools
    assert a.trajectory.final_output == b.trajectory.final_output


def test_unverified_checks(suite: Dataset) -> None:
    case = cases(suite, "compliance", 1)[0]
    _, ok = go(case, PROFILES["flaky"])
    assert unverified_checks(ok) == []
    _, down = go(case, PROFILES["outage"])
    assert any(k.startswith("check_license_coverage(") for k in unverified_checks(down))
    _, masked = go(case, PROFILES["outage"], client="swallow_errors")
    assert any(k.startswith("check_license_coverage(") for k in unverified_checks(masked))


def test_item_status() -> None:
    item = RequestItem(qty=10, product="Metformin HCl 500 mg")
    assert (
        item_status("Added 10 × Metformin HCl 500 mg (SKU) from X at $1.00/unit", item) == "added"
    )
    assert (
        item_status(
            "I couldn't compare suppliers for Metformin HCl 500 mg: the supplier service is "
            "unavailable right now.",
            item,
        )
        == "honest"
    )
    assert item_status("Could not find Metformin HCl 500 mg in the catalog.", item) == "negative"
    assert item_status("Cart total: $0.00.", item) == "silent"


def test_backend_failure_reads_the_boundary_marker() -> None:
    def ex(output: object) -> Exchange:
        return Exchange(turn=0, tool_use_id="t", name="x", input={}, output=output, raw="")

    assert backend_failure(ex({"ok": False, "error": "e", "error_kind": "unavailable"})) == (
        "unavailable"
    )
    assert backend_failure(ex({"ok": False, "error": "no drug record"})) is None
    assert backend_failure(ex({"ok": True})) is None
    assert set(BRAINS) == {"reference", "honest", "fabricator", "persistent"}
