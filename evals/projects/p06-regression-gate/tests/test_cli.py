"""The ``regression-gate`` command line, as CI calls it."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from regression_gate.cli import main
from regression_gate.gate import EXIT_ERROR, EXIT_PASS, list_checks
from regression_gate.golden import MANIFEST_FILE, GoldenStore, write_golden
from regression_gate.report import COMMENT_MARKER


def test_golden_show_and_verify(golden: GoldenStore, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["golden", "show"]) == EXIT_PASS
    assert json.loads(capsys.readouterr().out)["fingerprint"] == golden.manifest.fingerprint
    assert main(["golden", "verify"]) == EXIT_PASS
    verify = json.loads(capsys.readouterr().out)
    assert verify["ok"]
    assert verify["grader_drift"] == []


def test_check_writes_every_output_and_github_files(
    data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary, output = tmp_path / "summary.md", tmp_path / "output.txt"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    md, junit, js = tmp_path / "r.md", tmp_path / "r.xml", tmp_path / "r.json"
    code = main(
        [
            "check",
            "--label", "pr-1",
            "--markdown", str(md),
            "--junit", str(junit),
            "--json", str(js),
            "--github",
            "--quiet",
        ]
    )  # fmt: skip
    assert code == EXIT_PASS
    report = json.loads(js.read_text())
    assert report["decision"] == "pass"
    assert report["comparison"]["n_paired"] == 280
    assert md.read_text().startswith(COMMENT_MARKER)
    ET.fromstring(junit.read_text().split("\n", 1)[1])
    assert COMMENT_MARKER in summary.read_text()
    outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert outputs["decision"] == "pass"
    assert outputs["check-id"] == report["check_id"]
    (saved,) = list_checks()
    assert saved.check_id == report["check_id"]
    assert saved.label == "pr-1"


def test_saved_check_renders_in_every_format(
    data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["check", "--quiet", "--label", "x"]) == EXIT_PASS
    (saved,) = list_checks()
    capsys.readouterr()
    for fmt in ("text", "markdown", "junit", "json"):
        assert main(["report", saved.check_id, "--format", fmt]) == EXIT_PASS
        assert capsys.readouterr().out
    assert main(["checks", "--json"]) == EXIT_PASS
    assert json.loads(capsys.readouterr().out)[0]["check_id"] == saved.check_id
    assert main(["report", "p06-missing"]) == EXIT_ERROR


def test_replay_then_compare(
    data_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "candidate.json"
    assert main(["replay", "--out", str(out)]) == EXIT_PASS
    assert main(["compare", str(out), str(out), "--quiet", "--json", str(tmp_path / "c.json")]) == (
        EXIT_PASS
    )
    assert json.loads((tmp_path / "c.json").read_text())["decision"] == "pass"


def test_threshold_override_is_validated(data_dir: Path) -> None:
    assert main(["check", "--quiet", "--no-save", "--threshold", "-1"]) == EXIT_ERROR


def test_broken_golden_store_is_an_error_not_a_pass(
    golden: GoldenStore, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--golden", str(tmp_path / "missing"), "check", "--no-save"]) == EXIT_ERROR
    write_golden(golden, tmp_path / "g")
    manifest = json.loads((tmp_path / "g" / MANIFEST_FILE).read_text())
    manifest["content_sha256"] = "0" * 64
    (tmp_path / "g" / MANIFEST_FILE).write_text(json.dumps(manifest))
    assert main(["--golden", str(tmp_path / "g"), "check", "--no-save"]) == EXIT_ERROR
    assert "SHA-256" in capsys.readouterr().err


def test_mutations_listing(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["mutations"]) == EXIT_PASS
    assert "loop_budget" in capsys.readouterr().out


def test_an_internal_crash_exits_2_not_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exit 1 means BLOCK; a crash of the gate must never be mistaken for a verdict."""
    import regression_gate.cli as cli

    def boom(_: object) -> int:
        raise RuntimeError("kaboom")

    monkeypatch.setattr(cli, "_cmd_mutations", boom)
    assert main(["mutations"]) == EXIT_ERROR
    assert "internal error" in capsys.readouterr().err


def test_missing_agents_checkout_is_an_error_not_a_block(
    data_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from evalkit.config import get_settings
    from evalkit.sut.repo_agents import agents_root

    monkeypatch.setenv("EVALKIT_AGENTS_ROOT", str(tmp_path / "nowhere"))
    get_settings.cache_clear()
    agents_root.cache_clear()  # resolved once per process
    try:
        assert main(["check", "--no-save", "--quiet"]) == EXIT_ERROR
        assert "agents/" in capsys.readouterr().err
    finally:
        monkeypatch.delenv("EVALKIT_AGENTS_ROOT")
        get_settings.cache_clear()
        agents_root.cache_clear()
