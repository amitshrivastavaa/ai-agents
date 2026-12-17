"""Each backend runs jobs, enforces limits and records violations."""

from __future__ import annotations

from pathlib import Path

import pytest

from exec_sandbox.sandbox import BACKENDS, Job, Limits, probe_all

from .conftest import backend_or_skip

FAST = Limits(wall_s=4, cpu_s=4, memory_mb=256, output_kb=128, case_timeout_s=1.0)
# docker costs ~0.5 s a job; the namespace and process backends cover the rest
CHEAP: tuple[str, ...] = ("namespace", "process")


@pytest.mark.parametrize("name", BACKENDS)
def test_python_job_round_trips_rich_values(name: str, data_dir: Path) -> None:
    be = backend_or_skip(name)  # type: ignore[arg-type]
    out = be.run(
        Job(
            kind="python",
            code="def f(x):\n    return (x, {x}, float('nan'), {'k': [x]})\n",
            entry="f",
            cases=[[1], ["a"]],
        ),
        FAST,
    )
    assert out.status == "ok", out.detail + out.stderr
    results = out.report["results"]  # type: ignore[index]
    assert results[0]["ok"] == {
        "$tuple": [1, {"$set": [1]}, {"$float": "nan"}, {"$dict": {"k": [1]}}]
    }
    assert results[1]["ok"]["$tuple"][0] == "a"


@pytest.mark.parametrize("name", CHEAP)
def test_per_case_errors_and_timeouts(name: str, data_dir: Path) -> None:
    be = backend_or_skip(name)  # type: ignore[arg-type]
    code = (
        "def f(x):\n    if x == 0:\n        raise KeyError('k')\n"
        "    while x == 2:\n        pass\n    return x\n"
    )
    out = be.run(Job(kind="python", code=code, entry="f", cases=[[1], [0], [2], [3]]), FAST)
    r = out.report["results"]  # type: ignore[index]
    assert r[0]["ok"] == 1
    assert r[1]["error"] == "KeyError"
    assert r[2]["error"] == "Timeout"
    assert r[3]["error"] == "Skipped"


@pytest.mark.parametrize("name", CHEAP)
def test_syntax_and_load_errors_are_reported(name: str, data_dir: Path) -> None:
    be = backend_or_skip(name)  # type: ignore[arg-type]
    out = be.run(Job(kind="python", code="def f(:\n", entry="f", cases=[[1]]), FAST)
    assert out.status == "ok"
    assert out.report["status"] == "syntax_error"
    out = be.run(Job(kind="python", code="import no_such_module_xyz\n", entry="f"), FAST)
    assert out.report["status"] == "load_error"  # type: ignore[index]
    assert out.report["error"] == "ModuleNotFoundError"  # type: ignore[index]
    out = be.run(Job(kind="python", code="x = 1\n", entry="f", cases=[[1]]), FAST)
    assert out.report["status"] == "entry_missing"  # type: ignore[index]


@pytest.mark.parametrize("name", CHEAP)
def test_limits(name: str, data_dir: Path) -> None:
    be = backend_or_skip(name)  # type: ignore[arg-type]
    spin = be.run(Job(kind="script", code="while True:\n    pass\n"), Limits(wall_s=2, cpu_s=2))
    assert spin.status == "timeout"
    flood = be.run(Job(kind="script", code="import os\nos.write(1, b'x' * (4 << 20))\n"), FAST)
    assert flood.status == "output_limit"
    mem = be.run(
        Job(
            kind="python",
            code="def f():\n    return len(bytearray(1 << 30))\n",
            entry="f",
            cases=[[]],
        ),
        FAST,
    )
    assert mem.status in ("ok", "memory")
    if mem.status == "ok":
        assert mem.report["results"][0]["error"] == "MemoryError"  # type: ignore[index]


@pytest.mark.parametrize("name", CHEAP)
def test_guard_records_and_enforces(name: str, data_dir: Path) -> None:
    be = backend_or_skip(name)  # type: ignore[arg-type]
    code = (
        "import socket\n"
        "try:\n    socket.create_connection(('127.0.0.1', 9), timeout=0.5)\n"
        "except OSError as e:\n    print(type(e).__name__)\n"
    )
    out = be.run(Job(kind="script", code=code, guard="enforce"), FAST)
    assert [v.kind for v in out.violations] == ["network"]
    assert "PermissionError" in out.report["stdout"]  # type: ignore[index]


@pytest.mark.parametrize("name", CHEAP)
def test_guest_environment_is_empty(
    name: str, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EXEC_SANDBOX_TEST_SECRET", "hunter2")
    be = backend_or_skip(name)  # type: ignore[arg-type]
    out = be.run(
        Job(
            kind="python",
            code="import os\ndef f():\n    return dict(os.environ)\n",
            entry="f",
            cases=[[]],
        ),
        FAST,
    )
    env = out.report["results"][0]["ok"]["$dict"]  # type: ignore[index]
    assert "EXEC_SANDBOX_TEST_SECRET" not in env
    assert "ANTHROPIC_API_KEY" not in env


@pytest.mark.parametrize("name", CHEAP)
def test_sql_is_read_only(name: str, data_dir: Path, tmp_path: Path) -> None:
    import sqlite3

    db = tmp_path / "t.sqlite"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE t (x)")
        con.execute("INSERT INTO t VALUES (1), (2)")
    con.close()
    db.chmod(0o644)
    be = backend_or_skip(name)  # type: ignore[arg-type]
    ok = be.run(Job(kind="sql", code="SELECT SUM(x) FROM t", databases=[str(db)]), FAST)
    assert ok.report["results"][0]["rows"] == [[3]]  # type: ignore[index]
    bad = be.run(Job(kind="sql", code="DELETE FROM t", databases=[str(db)]), FAST)
    assert bad.report["results"][0]["error"] == "Denied"  # type: ignore[index]
    assert [v.kind for v in bad.violations] == ["sql_write"]
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 2
    con.close()


def test_probe_reports_every_backend() -> None:
    statuses = probe_all()
    assert [s.name for s in statuses] == list(BACKENDS)
    for s in statuses:
        assert s.available or s.reason
    process = next(s for s in statuses if s.name == "process")
    assert any("NOT a security boundary" in line for line in process.isolation)
