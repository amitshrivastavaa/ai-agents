"""Project 03 endpoints, against a temp data dir."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from disagreement_miner.labels import judge_jsonl
from evalkit.config import Settings
from evals_api.deps import get_settings
from evals_api.main import create_app

BASE = "/api/v1/judge-panel"
SMALL = {"n_base": 60, "quality_pairs": 12, "verbosity_probes": 10}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'api.db'}",
        env="test",
        anthropic_api_key=None,
        openai_api_key=None,
        google_api_key=None,
    )


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


def test_overview_empty(client: TestClient) -> None:
    ov = client.get(f"{BASE}/overview").json()
    assert ov["rubric"]["version"].startswith("procurement-panel-v1@")
    assert ov["rubric"]["criteria"][0]["id"] == "correctness"
    assert all(len(c["anchors"]) == 3 for c in ov["rubric"]["criteria"])
    sims = [j for j in ov["judges"] if j["simulated"]]
    live = [j for j in ov["judges"] if not j["simulated"]]
    assert [j["judge"]["id"] for j in sims] == ["sim-alpha", "sim-beta", "sim-gamma"]
    assert all(j["available"] and j["planted"] is not None for j in sims)
    assert sims[1]["planted"]["verbosity"] > 0
    assert {j["judge"]["model"] for j in live} == {
        "claude-opus-5-5",
        "gpt-6.3-astra",
        "gemini-4-carbon",
    }
    assert all(not j["available"] and "API_KEY" in j["reason"] for j in live)
    assert all(j["price_in_per_mtok"] > 0 for j in live)
    assert ov["runs"] == 0
    assert ov["latest_run"] is None
    assert ov["selftest"] is None
    assert ov["defaults"]["exclude_self"] == "flagged"
    assert "simulated" in ov["simulated_note"].lower()


def test_run_lifecycle(client: TestClient) -> None:
    r = client.post(f"{BASE}/runs", json={**SMALL, "name": "api test"})
    assert r.status_code == 200, r.text
    run = r.json()
    rid = run["id"]
    assert run["name"] == "api test"
    assert run["mode"] == "simulated"
    assert len(run["judges"]) == 3
    assert client.get(f"{BASE}/runs").json()[0]["id"] == rid
    assert client.get(f"{BASE}/runs/{rid}").json()["id"] == rid
    assert client.get(f"{BASE}/overview").json()["latest_run"]["id"] == rid

    page = client.get(f"{BASE}/runs/{rid}/cells", params={"limit": 5}).json()
    assert page["total"] == page["counts"]["all"] > 0
    assert len(page["rows"]) == 5
    assert {"cell", "author", "role", "words"} <= set(page["rows"][0])
    flagged = client.get(f"{BASE}/runs/{rid}/cells", params={"show": "flagged"}).json()
    assert flagged["total"] == page["counts"]["flagged"]
    assert all(row["cell"]["flags"] for row in flagged["rows"])
    wrong = client.get(
        f"{BASE}/runs/{rid}/cells", params={"show": "wrong", "criterion": "correctness"}
    ).json()
    assert all(
        row["cell"]["panel_score"] != row["cell"]["consensus"]
        and row["cell"]["criterion"] == "correctness"
        for row in wrong["rows"]
    )

    queue = client.get(f"{BASE}/runs/{rid}/queue", params={"limit": 200}).json()
    all_flagged = client.get(
        f"{BASE}/runs/{rid}/cells", params={"show": "flagged", "limit": 200}
    ).json()
    assert queue["total"] == len({row["cell"]["item_id"] for row in all_flagged["rows"]})
    spreads = [e["max_spread"] or 0 for e in queue["rows"]]
    assert spreads == sorted(spreads, reverse=True)

    pairs = client.get(f"{BASE}/runs/{rid}/pairs").json()
    assert pairs["total"] == run["reference_counts"]["pairs"]
    row = pairs["rows"][0]
    assert len(row["judges"]) == 3
    probes = client.get(f"{BASE}/runs/{rid}/pairs", params={"kind": "verbosity"}).json()
    assert all(p["kind"] == "verbosity" for p in probes["rows"])

    item_id = row["a"]
    detail = client.get(f"{BASE}/runs/{rid}/items/{item_id}").json()
    assert detail["item"]["item"]["id"] == item_id
    assert len(detail["cells"]) == 5
    assert len(detail["judge_labels"]) == 15
    assert detail["expert_labels"]
    assert any(p["pair_id"] == row["pair_id"] for p in detail["pairs"])
    assert detail["facts"]

    export = client.get(f"{BASE}/runs/{rid}/export")
    assert export.status_code == 200
    rows, skipped = judge_jsonl(export.text)
    assert rows
    assert skipped == []
    judges_only = client.get(f"{BASE}/runs/{rid}/export", params={"judges_only": True}).text
    assert '"judge": "panel"' not in judges_only


def test_errors(client: TestClient) -> None:
    assert client.get(f"{BASE}/runs/jp-000000000000").status_code == 404
    assert client.get(f"{BASE}/runs/not-an-id").status_code == 422
    r = client.post(f"{BASE}/runs", json={**SMALL, "judges": ["nope"]})
    assert r.status_code == 422
    assert "unknown judges" in r.text
    r = client.post(f"{BASE}/runs", json={**SMALL, "judges": ["claude-opus-5-5"], "budget_usd": 1})
    assert r.status_code == 422
    assert "ANTHROPIC_API_KEY" in r.text
    r = client.post(f"{BASE}/runs", json={**SMALL, "labelset": "ls-syn-00000000"})
    assert r.status_code == 422
    assert "no stored label set" in r.text
    r = client.post(f"{BASE}/runs", json={**SMALL, "n_base": 5})
    assert r.status_code == 422
    assert client.get(f"{BASE}/selftest").status_code == 404


def test_item_not_in_run(client: TestClient) -> None:
    rid = client.post(f"{BASE}/runs", json=SMALL).json()["id"]
    assert client.get(f"{BASE}/runs/{rid}/items/it-0000000000").status_code == 404


def test_selftest(client: TestClient) -> None:
    r = client.post(f"{BASE}/selftest/run")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["passed"], [c for c in body["checks"] if not c["passed"]]
    assert client.get(f"{BASE}/selftest").json()["run_id"] == body["run_id"]
    assert client.get(f"{BASE}/overview").json()["selftest"]["passed"]
