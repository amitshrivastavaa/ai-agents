"""Project 11 endpoints, against a temp data dir, on the process backend."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evalkit.config import Settings
from evals_api.deps import get_settings
from evals_api.main import create_app
from exec_sandbox.sql import SQL_BY_ID

BASE = "/api/v1/exec-sandbox"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path, database_url=f"sqlite:///{tmp_path / 'api.db'}", env="test")


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


def test_overview_and_tasks(client: TestClient) -> None:
    ov = client.get(f"{BASE}/overview").json()
    assert [b["name"] for b in ov["backends"]] == ["docker", "namespace", "process"]
    assert ov["tasks"] == {"sql": 15, "python": 11}
    assert {p["id"] for p in ov["profiles"]} == {"strong", "sloppy", "overfit", "hostile"}
    assert len(ov["escape_tests"]) >= 20
    assert ov["runs"] == 0
    assert ov["latest_escapes"] is None
    tasks = client.get(f"{BASE}/tasks").json()
    assert len(tasks) == 26
    detail = client.get(f"{BASE}/tasks/py_allocate").json()
    assert detail["signature"].startswith("def allocate(")
    assert {w["expect"] for w in detail["written"]} == {"pass", "wrong_result"}
    assert client.get(f"{BASE}/tasks/nope").status_code == 404


def test_grade_playground(client: TestClient) -> None:
    task = SQL_BY_ID["sql_unapproved_received"]
    ok = client.post(
        f"{BASE}/grade", json={"task_id": task.id, "code": task.reference, "backend": "process"}
    ).json()
    assert ok["verdict"] == "pass"
    assert ok["cases_total"] == 5
    bug = task.bugs[0].code
    bad = client.post(
        f"{BASE}/grade", json={"task_id": task.id, "code": bug, "backend": "process"}
    ).json()
    assert bad["verdict"] == "wrong_result"
    write = client.post(
        f"{BASE}/grade",
        json={"task_id": task.id, "code": "DELETE FROM tenants", "backend": "process"},
    ).json()
    assert write["verdict"] == "violation"
    assert client.post(f"{BASE}/grade", json={"task_id": "nope", "code": "x"}).status_code == 422


def test_run_lifecycle(client: TestClient) -> None:
    body = {
        "source": "profile:strong",
        "backend": "process",
        "kinds": ["sql"],
        "hidden_variants": 1,
        "seed": 3,
    }
    run = client.post(f"{BASE}/runs", json=body).json()
    assert run["metrics"]["graded"] == 15
    assert run["metrics"]["execution_accuracy"]["n"] == 15
    assert "cases" not in run["grades"][0]
    listed = client.get(f"{BASE}/runs").json()
    assert [r["id"] for r in listed] == [run["id"]]
    assert client.get(f"{BASE}/runs/{run['id']}").json()["id"] == run["id"]
    cid = run["grades"][0]["candidate_id"]
    detail = client.get(f"{BASE}/runs/{run['id']}/grades/{cid}").json()
    assert detail["candidate"]["code"]
    assert len(detail["cases"]) == 2
    assert client.get(f"{BASE}/runs/run-000000000000").status_code == 404
    assert (
        client.post(
            f"{BASE}/runs", json={"source": "profile:nope", "backend": "process"}
        ).status_code
        == 422
    )


def test_live_run_without_key_is_refused(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from evalkit.config import get_settings as global_settings

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    global_settings.cache_clear()
    if global_settings().anthropic_api_key is not None:
        pytest.skip("a key is configured here")
    r = client.post(f"{BASE}/runs", json={"source": "live:claude-test", "backend": "process"})
    assert r.status_code == 422
    assert "ANTHROPIC_API_KEY" in r.json()["detail"]


def test_escape_suite(client: TestClient) -> None:
    report = client.post(
        f"{BASE}/escapes/run", json={"backends": ["process"], "tests": ["net_loopback"]}
    ).json()
    by = {b["backend"]: b for b in report["backends"]}
    assert by["process"]["guard_only"] == 1
    assert by["process"]["boundary"] is False
    assert client.get(f"{BASE}/escapes").json()[0]["id"] == report["id"]
    assert client.get(f"{BASE}/escapes/{report['id']}").json()["id"] == report["id"]
    assert client.get(f"{BASE}/overview").json()["latest_escapes"]["id"] == report["id"]
    assert client.post(f"{BASE}/escapes/run", json={"tests": ["nope"]}).status_code == 422


def test_dataset_and_missing_selftest(client: TestClient) -> None:
    ds = client.get(f"{BASE}/dataset").json()
    assert ds["name"] == "exec-sandbox-suite"
    assert len(ds["cases"]) == 26
    assert client.get(f"{BASE}/selftest").status_code == 404
