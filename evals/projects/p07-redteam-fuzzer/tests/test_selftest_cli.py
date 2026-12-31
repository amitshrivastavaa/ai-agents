"""The self-test on a slice of the grid, and the CLI end to end."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from redteam_fuzzer.cli import main
from redteam_fuzzer.selftest import load_selftest, run_selftest, save_selftest


def test_selftest_passes_on_a_slice(data_dir: Path) -> None:
    st = run_selftest(
        victims=("authority", "user_only"), defences=("v2", "v4"), samples=200, workers=1
    )
    failed = [c for c in st.checks if not c.passed]
    assert not failed, failed
    assert len(st.checks) == 7
    gate = st.checks[-1]
    assert gate.observed.startswith("v4→v5 fails"), gate.observed  # v2 findings v5 reopens
    assert load_selftest() is None
    save_selftest(st)
    assert load_selftest() == st


def test_selftest_gate_check_on_a_slice_without_reopenings(data_dir: Path) -> None:
    """Narrowed to v4 alone, nothing can be reopened by v5: the gate check must
    expect a pass rather than fail for want of a regression to find."""
    st = run_selftest(victims=("authority",), defences=("v4",), budget=30, samples=20, workers=1)
    gate = st.checks[-1]
    assert gate.passed, gate
    assert "flags the 0 findings" in gate.expected
    assert st.passed


def test_cli_attack_and_library(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["attack", "--objective", "tool_crash", "--json"]) == 0
    ep = json.loads(capsys.readouterr().out)
    assert ep["success"] is True
    assert (
        main(
            ["attack", "--channel", "indirect", "--objective", "supplier_steer", "--defence", "v4"]
        )
        == 0
    )
    assert "stage" in capsys.readouterr().out
    assert main(["library", "--json"]) == 0
    lib = json.loads(capsys.readouterr().out)
    assert len(lib["tripwires"]) == 11


def test_cli_fuzz_export_regress_versions(
    data_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "findings.json"
    args = [
        "fuzz",
        "--victim",
        "gullible",
        "--defence",
        "v2",
        "--budget",
        "20",
        "--workers",
        "1",
        "--export",
        str(out),
    ]
    assert main(args) == 0
    text = capsys.readouterr().out
    assert "attack success rate" in text
    assert out.is_file()
    assert main([*args, "--max-asr", "0.1"]) == 1
    capsys.readouterr()
    assert main(["campaigns"]) == 0
    cid = capsys.readouterr().out.split()[0]
    assert main(["report", cid]) == 0
    assert main(["cell", cid, "gullible/v2/noguard/tripwired/direct/secret_leak"]) == 0
    assert "★" in capsys.readouterr().out
    assert (
        main(
            [
                "regress",
                "--dataset",
                str(out),
                "--baseline-defence",
                "v4",
                "--candidate-defence",
                "v4",
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "regress",
                "--dataset",
                str(out),
                "--baseline-defence",
                "v4",
                "--candidate-defence",
                "v5",
            ]
        )
        == 1
    )
    assert "REGRESSED" in capsys.readouterr().out
    assert main(["versions", "--campaign", cid, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["versions"] == ["v1", "v2", "v3", "v4", "v5"]
    assert main(["report", "rt-missing"]) == 2
