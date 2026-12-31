"""Project 08 endpoints, against a temp data dir."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evalkit.config import Settings
from evals_api.deps import get_settings
from evals_api.main import create_app

BASE = "/api/v1/disagreement-miner"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path, database_url=f"sqlite:///{tmp_path / 'api.db'}", env="test")


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


def test_overview_empty(client: TestClient) -> None:
    ov = client.get(f"{BASE}/overview").json()
    assert [c["id"] for c in ov["criteria"]] == [
        "correctness",
        "grounding",
        "compliance",
        "handling",
        "communication",
    ]
    assert len(ov["panel"]) == 5
    assert len(ov["features"]) == 19
    assert {g["id"] for g in ov["planted_gaps"]} >= {"cold_chain", "dea_paperwork"}
    assert ov["rubric_v1"]["version"] == "v1"
    assert ov["datasets"] == 0
    assert ov["studies"] == 0
    assert ov["latest_study"] is None
    assert ov["selftest"] is None
    assert client.get(f"{BASE}/selftest").status_code == 404


def test_study_flow(client: TestClient) -> None:
    r = client.post(f"{BASE}/studies", json={"items": 300, "seed": 7, "rounds": 3})
    assert r.status_code == 200, r.text
    st = r.json()
    sid = st["id"]
    assert st["splits"] == {"mining": 150, "validation": 75, "test": 75}
    assert len(st["rubrics"]) >= 2
    assert st["kappa_final"] > st["kappa_v1"]
    assert st["disagreements_final"]["judge_lenient"] < st["disagreements_v1"]["judge_lenient"]
    assert "disagreements" not in st
    assert client.get(f"{BASE}/studies").json()[0]["id"] == sid
    assert client.get(f"{BASE}/studies/{sid}").json()["id"] == sid
    ov = client.get(f"{BASE}/overview").json()
    assert ov["studies"] == 1
    assert ov["datasets"] == 1

    page = client.get(f"{BASE}/studies/{sid}/disagreements", params={"limit": 5}).json()
    assert page["total"] > 5
    assert len(page["rows"]) == 5
    fixed = client.get(
        f"{BASE}/studies/{sid}/disagreements",
        params={"change": "fixed", "criterion": "grounding", "split": "test"},
    ).json()
    assert fixed["total"] > 0
    assert all(x["criterion"] == "grounding" and x["final_kind"] == "agree" for x in fixed["rows"])

    row = fixed["rows"][0]
    item = client.get(f"{BASE}/studies/{sid}/item", params={"item_id": row["item_id"]}).json()
    assert item["item"]["id"] == row["item_id"]
    assert item["split"] == "test"
    assert len(item["human"]) == 3 * 5
    assert item["judges"][0]["version"] == "v1"
    assert len(item["judges"]) == 2
    v1, final = item["judges"]
    assert v1["scores"]["grounding"] == row["v1_score"]
    assert final["scores"]["grounding"] == row["final_score"]
    assert v1["prompt"] != final["prompt"]
    assert item["item"]["reply"] in v1["prompt"]
    assert client.get(f"{BASE}/studies/{sid}/item", params={"item_id": "nope"}).status_code == 404

    proposals = client.get(f"{BASE}/studies/{sid}/proposals").json()
    assert any(p["decision"] == "accepted" for p in proposals)
    cid = st["rounds"][0]["clusters"][0]["id"]
    assert client.get(f"{BASE}/studies/{sid}/clusters/{cid}").json()["id"] == cid
    assert client.get(f"{BASE}/studies/{sid}/clusters/zzz").status_code == 404
    csv_resp = client.get(f"{BASE}/studies/{sid}/export.csv")
    assert csv_resp.headers["content-type"].startswith("text/csv")
    assert csv_resp.text.startswith("item_id,criterion")


def test_study_errors(client: TestClient) -> None:
    assert client.get(f"{BASE}/studies/st-0000000000").status_code == 404
    assert client.get(f"{BASE}/studies/../etc").status_code in (404, 422)
    assert client.post(f"{BASE}/studies", json={"judge": "gpt"}).status_code == 422
    assert client.post(f"{BASE}/studies", json={"drafter": "ingested"}).status_code == 422
    assert client.post(f"{BASE}/studies", json={"dataset": "ls-in-00000000"}).status_code == 422
    assert client.post(f"{BASE}/studies", json={"items": 10}).status_code == 422
    r = client.post(f"{BASE}/studies", json={"judge": "live:claude-test", "items": 120})
    assert r.status_code == 422
    assert "ANTHROPIC_API_KEY" in r.json()["detail"]


def test_datasets_ingest_and_export(client: TestClient) -> None:
    syn = client.post(f"{BASE}/datasets/synthetic", json={"items": 80, "seed": 3}).json()
    assert syn["items"] == 80
    assert syn["annotators"] == 5
    detail = client.get(f"{BASE}/datasets/{syn['id']}").json()
    assert len(detail["items"]) == 20
    assert sum(detail["labels_per_annotator"].values()) == syn["human_labels"]

    native = client.get(f"{BASE}/datasets/{syn['id']}/export").json()
    content = next(iter(native["files"].values()))
    r = client.post(
        f"{BASE}/datasets/ingest", json={"name": "copy", "format": "native", "content": content}
    )
    assert r.status_code == 200, r.text
    assert r.json()["labelset"]["human_labels"] == syn["human_labels"]
    assert r.json()["report"]["skipped"] == []

    files = client.get(f"{BASE}/datasets/{syn['id']}/export", params={"format": "csv"}).json()[
        "files"
    ]
    r = client.post(
        f"{BASE}/datasets/ingest",
        json={
            "name": "csv",
            "format": "csv",
            "content": files["items.csv"],
            "labels_csv": files["labels.csv"],
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["labelset"]["with_context"] == 0

    studio = client.get(
        f"{BASE}/datasets/{syn['id']}/export", params={"format": "label-studio"}
    ).json()["files"]
    tasks = json.loads(next(iter(studio.values())))
    jl = "\n".join(
        json.dumps({"item_id": t["data"]["item_id"], "criterion": "handling", "score": 2})
        for t in tasks
    )
    r = client.post(
        f"{BASE}/datasets/ingest",
        json={
            "name": "studio",
            "format": "label-studio",
            "content": json.dumps(tasks),
            "judge_jsonl": jl + "\n{broken",
        },
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["labelset"]["judge_labels"] == 80
    assert len(out["report"]["skipped"]) == 1
    sid = out["labelset"]["id"]
    st = client.post(f"{BASE}/studies", json={"dataset": sid, "judge": "ingested", "items": 80})
    assert st.status_code == 200, st.text
    assert st.json()["rounds"][0]["proposals"] == []

    assert client.get(f"{BASE}/datasets").json()[0]["id"]
    assert client.get(f"{BASE}/datasets/ls-in-00000000").status_code == 404
    bad = [
        {"name": "x", "format": "native", "content": "{nope"},
        {"name": "x", "format": "native", "content": "[]"},
        {"name": "x", "format": "csv", "content": "id,request,reply\n"},
        {"name": "x", "format": "label-studio", "content": "{}"},
        {"name": "x", "format": "native", "content": json.dumps({"items": [{"id": ""}]})},
    ]
    for body in bad:
        assert client.post(f"{BASE}/datasets/ingest", json=body).status_code == 422, body


def test_selftest_endpoint(client: TestClient) -> None:
    r = client.post(f"{BASE}/selftest/run")
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["passed"], [c for c in rep["checks"] if not c["passed"]]
    assert len(rep["checks"]) == 10
    assert client.get(f"{BASE}/selftest").json()["passed"]
