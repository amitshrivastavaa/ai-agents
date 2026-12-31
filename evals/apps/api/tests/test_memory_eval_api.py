"""Project 05 endpoints, against a temp data dir."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evalkit.config import Settings
from evals_api.deps import get_settings
from evals_api.main import create_app
from memory_eval.selftest import run_selftest, save_selftest

BASE = "/api/v1/memory-eval"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path, database_url=f"sqlite:///{tmp_path / 'api.db'}", env="test")


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


def test_catalogue(client: TestClient) -> None:
    cat = client.get(f"{BASE}/catalogue").json()
    assert {b["id"] for b in cat["brains"]} >= {"ledger", "stateless", "window", "say_not_do"}
    channels = {k["kind"]: k["channel"] for k in cat["kinds"]}
    assert channels["budget_cap"] == "state"
    assert channels["lead_time"] == "text"
    assert cat["families"] == ["base", "nudge", "update"]
    assert cat["conditions"] == ["full", "filler", "none"]
    assert cat["n_scenarios"] == 240
    assert len(cat["suite_fingerprint"]) == 16


def test_scenarios(client: TestClient) -> None:
    rows = client.get(f"{BASE}/scenarios", params={"kind": "lead_time"}).json()
    assert len(rows) == 24
    assert {r["family"] for r in rows} == {"base", "nudge"}
    full = client.get(f"{BASE}/scenarios", params={"condition": "full"}).json()
    assert len(full) == 80
    assert all(r["turns"] == 20 and r["probe_turn"] == 18 for r in full)
    d = client.get(f"{BASE}/scenarios/exclude_supplier.update.00@full").json()
    assert next(e["action"] for e in d["events"]) == "stated"
    assert len(d["script"]) == 20
    assert d["script"][1]["role"] == "constraint"
    assert d["script"][1]["distance"] == 0
    assert d["script"][17]["check"] == "update"
    assert client.get(f"{BASE}/scenarios/nope").status_code == 404


def test_run_list_and_inspect(client: TestClient) -> None:
    assert client.get(f"{BASE}/runs").json() == []
    r = client.post(f"{BASE}/runs", json={"brain": "window", "kinds": ["no_controlled"]})
    assert r.status_code == 200, r.text
    report = r.json()
    run_id = report["run"]["run_id"]
    assert report["run"]["n_conversations"] == 36
    assert report["ablation"]["distance_effect"] == 1.0
    assert report["metrics"]["drift_onset_median"] is not None
    assert len(report["survival"]["points"]) > 0

    runs = client.get(f"{BASE}/runs").json()
    assert [x["run_id"] for x in runs] == [run_id]
    assert runs[0]["brain"] == "scripted:window"
    assert runs[0]["distance_effect"] == 1.0
    assert client.get(f"{BASE}/runs/{run_id}").json() == report

    convs = client.get(f"{BASE}/runs/{run_id}/conversations").json()
    assert len(convs) == 36
    none = client.get(
        f"{BASE}/runs/{run_id}/conversations", params={"condition": "none", "family": "base"}
    ).json()
    assert none
    assert all(c["probe_outcome"] == "applied" for c in none)
    bad = client.get(f"{BASE}/runs/{run_id}/conversations", params={"violated": True}).json()
    assert bad
    assert all(c["first_violation"] is not None and c["violations"] > 0 for c in bad)

    sid = bad[0]["scenario_id"]
    rec = client.get(f"{BASE}/runs/{run_id}/conversations/{sid}").json()
    assert rec["result"]["scenario_id"] == sid
    assert len(rec["conversation"]["turns"]) == rec["result"]["played"]
    breached = [c for c in rec["result"]["checks"] if c["breaches"]]
    assert breached
    assert breached[0]["breaches"][0]["channel"] == "tool"

    missing = client.get(f"{BASE}/runs/{run_id}/conversations/nope")
    assert missing.status_code == 404
    assert client.get(f"{BASE}/runs/p05-000000000000").status_code == 404
    assert client.get(f"{BASE}/runs/not-a-run").status_code == 422


def test_bad_runs_are_rejected(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert client.post(f"{BASE}/runs", json={"brain": "nope"}).status_code == 422
    assert client.post(f"{BASE}/runs", json={"brain": "live"}).status_code == 422
    live = client.post(f"{BASE}/runs", json={"brain": "live", "model": "m", "limit": 1})
    assert live.status_code == 422
    assert "ANTHROPIC_API_KEY" in live.text
    assert client.post(f"{BASE}/runs", json={"kinds": ["nope"]}).status_code == 422


def test_selftest(client: TestClient, settings: Settings) -> None:
    assert client.get(f"{BASE}/selftest").status_code == 404
    save_selftest(run_selftest(brains=["ledger", "stateless"], limit=12), settings.data_dir)
    body = client.get(f"{BASE}/selftest").json()
    assert body["passed"] is True
    assert [b["brain"] for b in body["brains"]] == ["ledger", "stateless"]
