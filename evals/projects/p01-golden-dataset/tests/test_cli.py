"""The ``golden-dataset`` CLI, end to end against a temporary data dir."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from evalkit.config import get_settings
from golden_dataset.cli import main

from .conftest import REPO_ROOT


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("EVALKIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("EVALKIT_LOG_LEVEL", "WARNING")
    monkeypatch.delenv("EVALKIT_SIGNING_KEY", raising=False)
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str]:
    code = main(list(argv))
    return code, capsys.readouterr().out


def test_build_audit_list_show(
    data_dir: Path, refs_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = data_dir / "cfg.json"
    cfg.write_text(
        json.dumps({"min_per_stratum": 3, "min_holdout": 10, "reference_globs": ["refs/*.md"]})
    )
    code, out = run(
        capsys,
        "build",
        "--config",
        str(cfg),
        "--name",
        "cli-golden",
        "--size",
        "60",
        "--repo-root",
        str(refs_root),
    )
    assert code == 0, out
    assert "60 cases" in out
    assert (data_dir / "datasets" / "cli-golden" / "1.0.0" / "manifest.json").is_file()

    code, out = run(capsys, "audit", "cli-golden")
    assert code == 0
    assert "PASSED" in out
    code, out = run(capsys, "audit", "cli-golden", "--json")
    assert json.loads(out)["passed"] is True
    code, out = run(capsys, "list", "--json")
    assert {"cli-golden", "procurement-golden"} <= {d["name"] for d in json.loads(out)}
    code, out = run(capsys, "show", "cli-golden")
    assert json.loads(out)["counts"]["total"] == 60

    code, out = run(capsys, "reproduce", "cli-golden@1.0.0", "--repo-root", str(refs_root))
    assert code == 0
    assert "DIFFERS" not in out


def test_baseline_and_diff(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out = run(capsys, "baseline", "--agent", "oracle", "--split", "dev", "--json")
    assert code == 0
    a = json.loads(out)["run_id"]
    code, out = run(capsys, "baseline", "--agent", "noisy:0.2", "--split", "dev", "--no-store")
    assert code == 0
    assert "pass rate" in out
    b = next(p.stem for p in (data_dir / "baselines").rglob("*.json") if p.stem != a)
    code, out = run(capsys, "diff", a, b)
    assert code == 0
    assert "regressions" in out
    code, out = run(capsys, "diff", a, b, "--json")
    assert json.loads(out)["pass_rate_a"] == 1.0
    assert (data_dir / "evalkit.db").is_file()


def test_pii_bench(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out = run(capsys, "pii-bench", "--docs", "50", "--json")
    assert code == 0
    assert json.loads(out)["recall"] >= 0.99
    code, _ = run(capsys, "pii-bench", "--docs", "20", "--min-recall", "1.01")
    assert code == 1


def test_errors_exit_2(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["audit", "no-such-dataset"]) == 2
    assert main(["baseline", "--agent", "bogus"]) == 2
    assert main(["diff", "p01-a", "p01-b"]) == 2
    assert "error:" in capsys.readouterr().err


def test_ingest_cli(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    if not (REPO_ROOT / "agents").is_dir():
        pytest.skip("needs the full repository for reference corpora")
    rows = data_dir / "rows.jsonl"
    rows.write_text(
        json.dumps(
            {
                "input": "A 50 kg patient is ordered cefazolin 25 mg/kg. Dose in mg? "
                "Answer as a number.",
                "expected": {"answer_type": "numeric", "answer": 1250, "tolerance": 0.05},
                "category": "dosage",
                "difficulty": "easy",
            }
        )
        + "\n"
    )
    code, out = run(capsys, "ingest", "procurement-golden@1.0.0", str(rows), "--version", "1.1.0")
    assert code == 0, out
    assert "ingested 1 cases" in out
    code, out = run(capsys, "audit", "procurement-golden@1.1.0")
    assert code == 0
