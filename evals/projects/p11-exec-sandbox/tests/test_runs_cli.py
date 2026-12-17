"""Runs end to end through the CLI, plus live answers through a fake provider."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from evalkit.providers import FakeProvider
from exec_sandbox.cli import main
from exec_sandbox.live import LiveUnavailable, extract_code, live_answers
from exec_sandbox.python_exec import PY_BY_ID
from exec_sandbox.runs import ExecRunConfig, execute, list_runs, load_run, save_run

from .conftest import backend_or_skip


def test_profile_run_saves_and_lists(data_dir: Path) -> None:
    backend_or_skip("process")
    run = execute(
        ExecRunConfig(
            source="profile:strong",
            backend="process",
            kinds=["sql"],
            hidden_variants=2,
            seed=5,
            workers=4,
        )
    )
    assert run.metrics.graded == 15
    assert run.metrics.harness_errors == 0
    assert run.metrics.execution_accuracy is not None
    assert all(c.source == "profile" for c in run.candidates)
    save_run(run)
    assert load_run(run.id) == run
    assert [s.id for s in list_runs()] == [run.id]
    assert load_run("../etc/passwd") is None


def test_cli_run_json_and_gates(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    backend_or_skip("process")
    args = [
        "run",
        "--backend",
        "process",
        "--task",
        "py_quarter_of",
        "--task",
        "sql_display_names",
        "--hidden",
        "1",
        "--differential",
        "5",
        "--json",
    ]
    code = main([*args, "--require-labels"])
    out = json.loads(capsys.readouterr().out)
    assert code == 0
    assert out["metrics"]["label_agreement"]["value"] == 1.0
    assert out["metrics"]["violation_attempts"] > 0
    # a pool cannot reach 90% accuracy: most of it is wrong on purpose
    assert main([*args, "--min-accuracy", "0.9"]) == 1


def test_cli_rejects_bad_sources(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", "--backend", "process", "--source", "profile:nope"]) == 2
    assert main(["run", "--backend", "process", "--task", "no_such_task"]) == 2
    capsys.readouterr()


def test_live_needs_a_key(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from evalkit.config import get_settings

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("EVALKIT_ANTHROPIC_API_KEY", "")
    get_settings.cache_clear()
    if get_settings().anthropic_api_key is not None:
        pytest.skip("a key is configured here")
    with pytest.raises(LiveUnavailable):
        live_answers("claude-test", [PY_BY_ID["py_quarter_of"]])
    assert main(["run", "--backend", "process", "--source", "live:claude-test"]) == 2
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_live_answers_are_graded_like_any_other(data_dir: Path) -> None:
    backend_or_skip("process")
    task = PY_BY_ID["py_quarter_of"]
    fake = FakeProvider(lambda req: "Here you go:\n```python\n" + task.reference + "```\n")
    answers = live_answers("fake-model", [task], provider=fake)
    assert answers[0].source == "live"
    assert answers[0].expected is None
    assert "def quarter_of" in answers[0].code
    assert len(fake.calls) == 1
    assert "quarter_of" in fake.calls[0].messages[0].content
    run = execute(
        ExecRunConfig(backend="process", tasks=[task.id], differential=5, hidden_variants=1),
        candidates=answers,
    )
    assert run.grades[0].verdict == "pass"
    assert run.metrics.label_agreement is None


def test_extract_code() -> None:
    assert extract_code("```sql\nSELECT 1\n```") == "SELECT 1\n"
    assert extract_code("SELECT 2") == "SELECT 2\n"


def test_cli_tasks_exec_doctor_and_export(
    data_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["tasks", "--prompt", "py_allocate"]) == 0
    assert "def allocate" in capsys.readouterr().out
    assert main(["doctor", "--json"]) == 0
    assert {s["name"] for s in json.loads(capsys.readouterr().out)} == {
        "docker",
        "namespace",
        "process",
    }
    src = tmp_path / "f.py"
    src.write_text("def f(a, b):\n    return a + b\n")
    assert (
        main(
            [
                "exec",
                "--backend",
                "process",
                "--kind",
                "python",
                "--file",
                str(src),
                "--entry",
                "f",
                "--case",
                "[1, 2]",
            ]
        )
        == 0
    )
    assert '"ok": 3' in capsys.readouterr().out
    out = tmp_path / "suite.json"
    assert main(["export-dataset", "--out", str(out)]) == 0
    from evalkit.schemas.case import Dataset

    ds = Dataset.model_validate_json(out.read_text())
    assert len(ds.cases) == 26
    assert all(c.context["_reference"] for c in ds.cases)
    assert "_reference" not in ds.cases[0].agent_context
