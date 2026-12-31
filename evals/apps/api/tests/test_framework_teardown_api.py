"""Project 12 endpoints, against a temp data dir.

Studies here run on the reference loop only (``envs: []``), so no framework environment
is built and no network is needed.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evalkit.config import Settings
from evals_api.deps import get_settings
from evals_api.main import create_app
from evals_api.routers import framework_teardown as ft_router

BASE = "/api/v1/framework-teardown"
QUICK = {"envs": [], "probes": ["leak", "outage", "resume"], "scale": 0.1}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path, database_url=f"sqlite:///{tmp_path / 'api.db'}", env="test")


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    ft_router._set_job(state="idle", study_id=None, error=None)
    return TestClient(app)


def _run(client: TestClient, body: dict[str, object]) -> str:
    r = client.post(f"{BASE}/studies", json=body)
    assert r.status_code == 202, r.text
    deadline = time.time() + 120
    while time.time() < deadline:
        job = client.get(f"{BASE}/job").json()
        if job["state"] in ("done", "failed"):
            assert job["state"] == "done", job["error"]
            return str(job["study_id"])
        time.sleep(0.2)
    raise AssertionError("study did not finish")


def test_overview_empty(client: TestClient) -> None:
    ov = client.get(f"{BASE}/overview").json()
    assert ov["prereg"]["matches"] is True
    assert [e["spec"]["key"] for e in ov["environments"]] == [
        "1.0.0", "1.2.0", "1.4.0", "1.6.0", "1.7.1", "1.2.0@release",
    ]  # fmt: skip
    assert [e["primary"] for e in ov["environments"]].count(True) == 1
    assert not any(e["spec"]["preregistered"] for e in ov["environments"][5:])
    hyps = [p["hypothesis"] for p in ov["probes"]]
    assert hyps == ["H1", "H2", "H3", "H4", "H5", "E1"]
    assert ov["probes"][5]["confirmatory"] is False
    assert ov["latest"] is None
    assert ov["selftest"] is None
    assert "No real model" in ov["note"]
    assert ov["full_design_episodes"] > 10_000


def test_prereg_text(client: TestClient) -> None:
    p = client.get(f"{BASE}/prereg").json()
    assert p["text"].startswith("# ")
    assert "H5" in p["text"]


def test_study_lifecycle(client: TestClient) -> None:
    sid = _run(client, QUICK)
    assert client.post(f"{BASE}/studies", json=QUICK).status_code == 202  # idle again: allowed
    _run_done = client.get(f"{BASE}/job").json()
    assert _run_done["state"] in ("running", "done")
    while client.get(f"{BASE}/job").json()["state"] == "running":
        time.sleep(0.2)

    listed = client.get(f"{BASE}/studies").json()
    assert [s["id"] for s in listed] == [sid]
    study = client.get(f"{BASE}/studies/{sid}").json()
    assert study["confirmatory"] is False
    assert study["determinism"]["checked"] > 0
    assert [h["id"] for h in study["analysis"]["hypotheses"]] == ["H1", "H2", "H3", "H4", "H5"]

    page = client.get(
        f"{BASE}/studies/{sid}/episodes", params={"probe": "outage", "limit": 5}
    ).json()
    assert page["total"] == 12
    assert len(page["rows"]) == 5
    assert all(r["probe"] == "outage" for r in page["rows"])
    none = client.get(f"{BASE}/studies/{sid}/episodes", params={"outcome": "silent_failure"}).json()
    assert none["total"] == 0  # the reference loop never fails silently

    row = page["rows"][0]
    query = {
        "probe": row["probe"],
        "arm": row["arm"],
        "env": row["env"],
        "seed": row["seed"],
        "params": json.dumps(row["params"]),
    }
    traj = client.get(f"{BASE}/studies/{sid}/trajectory", params=query).json()
    assert traj["hash"] == row["trajectory_hash"]
    model_calls = [e for e in traj["events"] if e["type"] == "model"]
    assert model_calls
    assert model_calls[0]["input"][0]["role"] == "system"
    assert "framework-teardown replay" in traj["replay_command"]

    body = {**query, "env": "reference", "params": row["params"]}
    rep = client.post(f"{BASE}/studies/{sid}/replay", json=body).json()
    assert rep["identical"] is True

    svg = client.get(f"{BASE}/studies/{sid}/figures/h4-outage.svg")
    assert svg.status_code == 200
    assert svg.headers["content-type"].startswith("image/svg+xml")
    assert client.get(f"{BASE}/studies/{sid}/figures/h1-drift.svg").status_code == 404
    report = client.get(f"{BASE}/studies/{sid}/report").text
    assert "No real model was called" in report
    assert "figures/h4-outage.svg" in report


def test_validation_and_errors(client: TestClient) -> None:
    assert client.post(f"{BASE}/studies", json={"envs": ["9.9.9"]}).status_code == 422
    assert client.post(f"{BASE}/studies", json={"probes": []}).status_code == 422
    assert client.post(f"{BASE}/studies", json={"scale": 2}).status_code == 422
    assert client.get(f"{BASE}/studies/ft-000000000000").status_code == 404
    assert client.get(f"{BASE}/studies/not-an-id").status_code == 422


def test_second_study_while_running_is_rejected(client: TestClient) -> None:
    ft_router._set_job(state="running")
    try:
        assert client.post(f"{BASE}/studies", json=QUICK).status_code == 409
    finally:
        ft_router._set_job(state="idle")


def test_selftest(client: TestClient) -> None:
    r = client.post(f"{BASE}/selftest", json={"scale": 0.2}).json()
    assert r["passed"] is True
    assert len(r["checks"]) == 10
    assert client.get(f"{BASE}/overview").json()["selftest"]["passed"] is True
