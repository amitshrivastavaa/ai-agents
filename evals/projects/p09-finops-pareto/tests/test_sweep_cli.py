from __future__ import annotations

import asyncio
import csv
import io
import json
from collections import Counter
from pathlib import Path

import pytest

from evalkit.schemas import Split
from finops_pareto.cli import main
from finops_pareto.exports import (
    CASE_COLUMNS,
    CONFIG_COLUMNS,
    cases_csv,
    frontier_csv,
    frontier_json,
    frontier_png,
)
from finops_pareto.selftest import run_selftest
from finops_pareto.sweep import (
    LiveBackendUnavailableError,
    ParetoSweepSpec,
    SweepError,
    list_sweeps,
    load_sweep,
    reselect,
    run_sweep,
    sample_cases,
    save_sweep,
)

from .conftest import SMALL_SPEC, dataset, small_sweep


def test_sample_is_stratified_proportional_and_excludes_holdout() -> None:
    cases = sample_cases(dataset(), SMALL_SPEC)
    assert len(cases) == 120
    assert len({c.id for c in cases}) == 120
    assert all(c.split in (Split.DEV, Split.TEST) for c in cases)
    strata = Counter(c.strata.key for c in cases)
    assert len(strata) == 15
    assert max(strata.values()) - min(strata.values()) <= 3
    assert sample_cases(dataset(), SMALL_SPEC) == cases
    with pytest.raises(SweepError, match="only"):
        sample_cases(dataset(), ParetoSweepSpec(n_cases=1000))


def test_simulated_sweep_is_labelled_reconciled_and_paired() -> None:
    s = small_sweep()
    assert s.simulated
    assert s.backend == "simulated"
    assert s.simulation is not None
    assert all(r.reconciliation.ok for r in s.runs)
    assert all(len(r.cases) == 120 for r in s.runs)
    assert all([c.case_id for c in r.cases] == s.case_ids for r in s.runs)
    assert s.selection.target == 0.95
    assert set(s.analysis.estimates) == {c.id for c in SMALL_SPEC.configs}
    for r in s.runs:
        total = sum(c.cost_usd or 0.0 for c in r.cases)
        assert total == pytest.approx(r.reconciliation.reported_usd)
        assert r.reconciliation.recomputed_usd == pytest.approx(total, rel=1e-12)


def test_reselect_changes_only_the_selection() -> None:
    s = small_sweep()
    strict = reselect(s, target=0.999)
    assert strict.chosen is None
    assert strict.target == 0.999
    loose = reselect(s, target=0.5)
    assert loose.chosen is not None


def test_live_backend_needs_key_and_budget(data_dir: Path) -> None:
    with pytest.raises(SweepError, match="max_cost_usd"):
        asyncio.run(run_sweep(ParetoSweepSpec(backend="live", n_cases=20), dataset()))
    with pytest.raises(LiveBackendUnavailableError, match="API_KEY"):
        asyncio.run(
            run_sweep(ParetoSweepSpec(backend="live", n_cases=20, max_cost_usd=1.0), dataset())
        )


def test_persistence_roundtrip(data_dir: Path) -> None:
    s = small_sweep()
    save_sweep(s, data_dir)
    assert load_sweep(data_dir, s.id) == s
    listed = list_sweeps(data_dir)
    assert [x.id for x in listed] == [s.id]
    assert listed[0].simulated
    assert listed[0].reconciled
    for bad in ("../etc", "fp-../x", "nope"):
        with pytest.raises(KeyError):
            load_sweep(data_dir, bad)


def test_exports() -> None:
    s = small_sweep()
    rows = list(csv.DictReader(io.StringIO(frontier_csv(s))))
    assert tuple(rows[0]) == CONFIG_COLUMNS
    assert len(rows) == 5
    assert {r["simulated"] for r in rows} == {"true"}
    assert sum(r["selected"] == "true" for r in rows) == (1 if s.selection.chosen else 0)
    case_rows = list(csv.DictReader(io.StringIO(cases_csv(s))))
    assert tuple(case_rows[0]) == CASE_COLUMNS
    assert len(case_rows) == 5 * 120
    js = json.loads(frontier_json(s))
    assert js["simulated"] is True
    assert js["frontier"] == s.analysis.frontier
    png = frontier_png(s)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_cli_end_to_end(data_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["configs"]) == 0
    assert "cfg-" in capsys.readouterr().out
    assert main(["sweep", "--n-cases", "60", "--resamples", "200", "--json"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["simulated"] is True
    assert main(["sweeps"]) == 0
    assert "SIMULATED" in capsys.readouterr().out
    assert main(["frontier"]) == 0
    assert "SIMULATED sweep" in capsys.readouterr().out
    assert main(["frontier", "--format", "csv", "--target", "0.6"]) == 0
    assert capsys.readouterr().out.startswith("config_id,")
    assert main(["frontier", "--target", "0.999", "--fail-if-none"]) == 2
    capsys.readouterr()
    out = tmp_path / "exports"
    assert main(["export", "--out", str(out)]) == 0
    assert sorted(p.name for p in out.iterdir()) == [
        "cases.csv", "frontier.csv", "frontier.json", "frontier.png",
    ]  # fmt: skip
    assert main(["frontier", "fp-doesnotexist"]) == 1
    assert main(["sweep", "--backend", "live", "--n-cases", "20"]) == 1
    assert "max_cost_usd" in capsys.readouterr().err


def test_selftest_passes(data_dir: Path) -> None:
    result = run_selftest(data_dir)
    failed = [c.name for c in result.checks if not c.passed]
    assert failed == []
    assert len(result.checks) == 13
