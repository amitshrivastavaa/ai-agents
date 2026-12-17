"""Project 09 endpoints, against a temp data dir."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evalkit.config import Settings
from evals_api.deps import get_settings
from evals_api.main import create_app

BASE = "/api/v1/finops-pareto"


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
    assert len(ov["default_configs"]) == 5
    assert {p["id"] for p in ov["prompts"]} == {"standard", "lean", "checklist"}
    assert ov["live_available"] is False
    assert ov["sweeps"] == 0
    assert ov["latest_sweep"] is None
    assert ov["selftest"] is None
    assert all(p["input"] > 0 for p in ov["prices"])
    assert "rho" in ov["simulation"]


def test_sweep_lifecycle(client: TestClient) -> None:
    r = client.post(f"{BASE}/sweeps", json={"n_cases": 60, "n_resamples": 200})
    assert r.status_code == 200, r.text
    view = r.json()
    sid = view["id"]
    assert view["simulated"] is True
    assert view["n_cases"] == 60
    assert len(view["configs"]) == 5
    assert all(c["reconciliation"]["ok"] for c in view["configs"])
    assert view["frontier"]
    assert view["band"]
    assert client.get(f"{BASE}/sweeps").json()[0]["id"] == sid
    assert client.get(f"{BASE}/sweeps/{sid}").json()["selection"] == view["selection"]
    assert client.get(f"{BASE}/overview").json()["latest_sweep"]["id"] == sid

    sel = client.get(f"{BASE}/sweeps/{sid}/select", params={"target": 0.999}).json()
    assert sel["chosen"] is None
    assert sel["target"] == 0.999

    page = client.get(f"{BASE}/sweeps/{sid}/cases", params={"limit": 10}).json()
    assert page["total"] == 60
    assert len(page["rows"]) == 10
    assert set(page["rows"][0]["outcomes"]) == {c["config"]["id"] for c in view["configs"]}
    split = client.get(f"{BASE}/sweeps/{sid}/cases", params={"show": "split", "limit": 200}).json()
    assert all(r["split"] for r in split["rows"])
    wrong = client.get(
        f"{BASE}/sweeps/{sid}/cases", params={"wrong_for": "small-lean", "limit": 200}
    ).json()
    assert all(r["outcomes"]["small-lean"]["correct"] is False for r in wrong["rows"])
    assert client.get(f"{BASE}/sweeps/{sid}/cases", params={"wrong_for": "nope"}).status_code == 422

    csv_r = client.get(f"{BASE}/sweeps/{sid}/frontier.csv")
    assert csv_r.text.startswith("config_id,")
    assert "attachment" in csv_r.headers["content-disposition"]
    assert client.get(f"{BASE}/sweeps/{sid}/frontier.json").json()["simulated"] is True
    assert len(client.get(f"{BASE}/sweeps/{sid}/cases.csv").text.splitlines()) == 1 + 5 * 60
    png = client.get(f"{BASE}/sweeps/{sid}/frontier.png")
    assert png.headers["content-type"] == "image/png"
    assert png.content[:4] == b"\x89PNG"


def test_sweep_validation(client: TestClient) -> None:
    assert client.post(f"{BASE}/sweeps", json={"backend": "live"}).status_code == 422
    dup = {"id": "a-1", "label": "a", "model": "fake-large", "prompt": "lean"}
    r = client.post(f"{BASE}/sweeps", json={"configs": [dup, {**dup, "id": "a-2"}]})
    assert r.status_code == 422
    assert "identical" in r.text
    bad = {**dup, "model": "unpriced-model"}
    assert client.post(f"{BASE}/sweeps", json={"configs": [bad]}).status_code == 422
    assert client.post(f"{BASE}/sweeps", json={"n_cases": 5}).status_code == 422


def test_missing_sweep_and_bad_ids(client: TestClient) -> None:
    assert client.get(f"{BASE}/sweeps/fp-000000000000").status_code == 404
    assert client.get(f"{BASE}/sweeps/not-an-id").status_code == 422
    assert client.get(f"{BASE}/selftest").status_code == 404


def test_selftest_run(client: TestClient) -> None:
    r = client.post(f"{BASE}/selftest/run")
    assert r.status_code == 200
    assert r.json()["passed"] is True
    assert client.get(f"{BASE}/selftest").json()["passed"] is True
