"""Project 10 endpoints, against a temp data dir."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evalkit.config import Settings
from evals_api.deps import get_settings
from evals_api.main import create_app
from evals_api.routers import shadow_eval as shadow_router

BASE = "/api/v1/shadow-eval"
SMALL = {"n_requests": 4000, "rate": 0.3, "judge_rate": 0.2}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'api.db'}",
        env="test",
        anthropic_api_key=None,
    )


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


def test_overview_empty(client: TestClient) -> None:
    ov = client.get(f"{BASE}/overview").json()
    ids = {v["id"] for v in ov["versions"]}
    assert {"prod-v1.4", "cand-v1.5", "cand-v1.5-regressed"} <= ids
    assert ov["prod_version"] == "prod-v1.4"
    assert [m["metric"] for m in ov["monitors"]] == [
        "quality",
        "judge",
        "errors",
        "latency",
        "cost",
    ]
    assert ov["family_alpha"] == pytest.approx(0.05)
    assert ov["live_available"] is False
    assert ov["experiments"] == 0
    assert ov["latest_experiment"] is None
    assert ov["calibration"] is None
    assert ov["selftest"] is None
    assert {f["kind"] for f in ov["faults"]} >= {"wrong_supplier", "loop_abort"}
    assert {c["name"] for c in ov["checks"]} >= {"completed", "writes_correct"}


def test_experiment_lifecycle(client: TestClient) -> None:
    r = client.post(f"{BASE}/experiments", json={**SMALL, "candidate_version": "cand-v1.5-verbose"})
    assert r.status_code == 200, r.text
    exp = r.json()
    eid = exp["id"]
    assert exp["verdict"]["decision"] == "investigate"
    assert exp["isolation"]["violation_count"] == 0
    assert exp["arms"]["shadow"]["telemetry"] == "simulated"
    assert {a["metric"] for a in exp["alerts"]} >= {"latency", "cost"}
    monitors = {m["config"]["metric"]: m for m in exp["monitors"]}
    assert monitors["latency"]["history"]
    assert client.get(f"{BASE}/experiments").json()[0]["id"] == eid
    assert client.get(f"{BASE}/experiments/{eid}").json()["id"] == eid
    assert client.get(f"{BASE}/overview").json()["latest_experiment"]["id"] == eid

    page = client.get(f"{BASE}/experiments/{eid}/pairs", params={"limit": 10}).json()
    assert page["total"] == exp["pairs"]
    assert len(page["rows"]) == 10
    assert sum(page["counts"].values()) == exp["pairs"]
    for key in ("user_email", "client_ip", "user_id", "session_id"):
        assert key not in page["rows"][0]["request"]

    disagree = client.get(
        f"{BASE}/experiments/{eid}/pairs", params={"outcome": "disagree", "limit": 200}
    ).json()
    assert all(p["outcome"] in ("win", "loss") for p in disagree["rows"])
    judged = client.get(f"{BASE}/experiments/{eid}/pairs", params={"judged": True}).json()
    assert judged["total"] == exp["judge"]["judged"]

    with_traj = client.get(
        f"{BASE}/experiments/{eid}/pairs", params={"with_trajectories": True}
    ).json()
    assert with_traj["total"] > 0
    idx = with_traj["rows"][0]["index"]
    ex = client.get(f"{BASE}/experiments/{eid}/pairs/{idx}/trajectories")
    assert ex.status_code == 200, ex.text
    assert ex.json()["prod"]["steps"]
    assert ex.json()["shadow"]["steps"]
    no_traj = next(p["index"] for p in page["rows"] if not p["has_trajectories"])
    assert client.get(f"{BASE}/experiments/{eid}/pairs/{no_traj}/trajectories").status_code == 404

    if page["failures"]:
        f = next(iter(page["failures"]))
        filtered = client.get(f"{BASE}/experiments/{eid}/pairs", params={"failure": f}).json()
        assert all(f in p["shadow"]["failures"] for p in filtered["rows"])


def test_experiment_errors(client: TestClient) -> None:
    assert client.get(f"{BASE}/experiments/sx-000000000000").status_code == 404
    assert client.get(f"{BASE}/experiments/../etc").status_code == 404
    assert client.get(f"{BASE}/experiments/nope").status_code == 422
    r = client.post(f"{BASE}/experiments", json={**SMALL, "candidate_version": "nope"})
    assert r.status_code == 422
    r = client.post(
        f"{BASE}/experiments",
        json={**SMALL, "candidate_version": "model:claude-sonnet-5-5", "shadow_budget_usd": 1},
    )
    assert r.status_code == 422
    assert "API_KEY" in r.json()["detail"]
    r = client.post(f"{BASE}/experiments", json={**SMALL, "judge": "llm"})
    assert r.status_code == 422
    r = client.post(
        f"{BASE}/experiments",
        json={**SMALL, "candidate_version": "model:claude-sonnet-5-5"},
    )
    assert r.status_code == 422  # live without a spend cap
    assert client.post(f"{BASE}/experiments", json={"rate": 0}).status_code == 422


async def test_experiment_lock(client: TestClient) -> None:
    async with shadow_router._experiment_lock:
        assert client.post(f"{BASE}/experiments", json=SMALL).status_code == 409


def test_calibration(client: TestClient) -> None:
    assert client.get(f"{BASE}/calibration").status_code == 404
    r = client.post(f"{BASE}/calibration/run", json={"replicates": 100, "n_pairs": 800})
    assert r.status_code == 200, r.text
    cal = r.json()
    assert {m["method"] for m in cal["methods"]} == {
        "betting",
        "msprt",
        "naive_peeking",
        "fixed_horizon",
    }
    assert cal["curves"]["betting"]
    assert client.get(f"{BASE}/calibration").json()["id"] == cal["id"]
    assert client.get(f"{BASE}/overview").json()["calibration"]["id"] == cal["id"]
    missing = client.post(f"{BASE}/calibration/run", json={"from_aa": "sx-000000000000"})
    assert missing.status_code == 404


def test_calibration_from_experiments(client: TestClient) -> None:
    aa = client.post(f"{BASE}/experiments", json={**SMALL, "judge": "off"}).json()["id"]
    reg = client.post(
        f"{BASE}/experiments",
        json={**SMALL, "judge": "off", "candidate_version": "cand-v1.5-regressed"},
    ).json()["id"]
    r = client.post(
        f"{BASE}/calibration/run",
        json={"replicates": 60, "n_pairs": 500, "from_aa": aa, "from_regression": reg},
    )
    assert r.status_code == 200, r.text
    assert aa in r.json()["spec"]["source"]
    assert reg in r.json()["spec"]["source"]


def test_selftest_missing(client: TestClient) -> None:
    assert client.get(f"{BASE}/selftest").status_code == 404
