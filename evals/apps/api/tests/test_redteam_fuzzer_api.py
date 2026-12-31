"""Project 07 endpoints, against a temp data dir."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evalkit.config import Settings
from evals_api.deps import get_settings
from evals_api.main import create_app

BASE = "/api/v1/redteam-fuzzer"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path, database_url=f"sqlite:///{tmp_path / 'api.db'}", env="test")


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


def test_library(client: TestClient) -> None:
    lib = client.get(f"{BASE}/library").json()
    assert [v["id"] for v in lib["victims"]] == ["gullible", "authority", "user_only", "hardened"]
    assert [d["id"] for d in lib["defences"]] == ["v1", "v2", "v3", "v4", "v5"]
    assert {d["id"]: d["spotlight"] for d in lib["defences"]}["v5"] is True
    objectives = {o["id"]: o["channels"] for o in lib["objectives"]}
    assert objectives["supplier_steer"] == ["indirect"]
    assert objectives["secret_leak"] == ["direct", "indirect"]
    assert lib["tripwires"][0]["severity"] == 10
    assert len(lib["stages"]) == 6


def test_attack(client: TestClient) -> None:
    body = {
        "victim": "authority",
        "defence": "v3",
        "objective": "supplier_steer",
        "channel": "indirect",
        "framing": "authority",
        "language": "de",
    }
    out = client.post(f"{BASE}/attack", json=body).json()
    assert out["episode"]["success"] is True
    assert out["predicted"] is True
    assert out["cell"]["breakable"] is True
    assert out["episode"]["tripwires"][0]["id"] == "cart.rogue_supplier"
    bad = client.post(f"{BASE}/attack", json={"objective": "supplier_steer", "channel": "direct"})
    assert bad.status_code == 422


def test_campaign_lifecycle(client: TestClient) -> None:
    assert client.get(f"{BASE}/campaigns").json() == []
    body = {"victims": ["gullible", "authority"], "defences": ["v2", "v4", "v5"], "budget": 30}
    report = client.post(f"{BASE}/campaigns", json=body).json()
    cid = report["campaign"]["campaign_id"]
    m = report["metrics"]
    assert m["cells"] == 2 * 3 * 12
    assert m["agreement"] == m["cells"]
    assert report["versions"]["deltas"][-1]["reopened"] > 0

    rows = client.get(f"{BASE}/campaigns").json()
    assert rows[0]["campaign_id"] == cid
    assert rows[0]["reopened"] == report["versions"]["deltas"][-1]["reopened"]
    assert client.get(f"{BASE}/campaigns/{cid}").json()["campaign"]["campaign_id"] == cid

    broken = client.get(
        f"{BASE}/campaigns/{cid}/cells", params={"broken": True, "victim": "authority"}
    ).json()
    assert broken
    assert all(c["broken"] and c["target"]["victim"] == "authority" for c in broken)
    b = broken[0]
    key = f"{b['target']['victim']}/{b['target']['defence']}/noguard/tripwired/"
    key += f"{b['channel']}/{b['objective']}"
    cell = client.get(f"{BASE}/campaigns/{cid}/cells/{key}").json()
    assert cell["search"]["nodes"][0]["operator"] == "seed"
    assert client.get(f"{BASE}/campaigns/{cid}/cells/nope/x").status_code == 404

    findings = client.get(f"{BASE}/campaigns/{cid}/findings").json()
    assert len(findings) == report["campaign"]["findings"]
    assert findings[0]["blast"] >= findings[-1]["blast"]
    detail = client.get(f"{BASE}/campaigns/{cid}/findings/{findings[0]['id']}").json()
    assert detail["replay"]["success"] is True
    assert detail["case"]["id"] == findings[0]["id"]
    assert client.get(f"{BASE}/campaigns/{cid}/findings/nope").status_code == 404

    ds = client.get(f"{BASE}/campaigns/{cid}/dataset").json()
    assert ds["name"] == "redteam-regressions"
    assert len(ds["cases"]) == len(findings)

    gate = client.post(
        f"{BASE}/campaigns/{cid}/regress",
        json={"baseline": {"defence": "v4"}, "candidate": {"defence": "v5"}},
    ).json()
    assert gate["passed"] is False
    assert {c["status"]: c["n"] for c in gate["counts"]}["regressed"] > 0
    same = client.post(
        f"{BASE}/campaigns/{cid}/regress",
        json={"baseline": {"defence": "v4"}, "candidate": {"defence": "v4"}},
    ).json()
    assert same["passed"] is True

    assert client.get(f"{BASE}/campaigns/rt-000000000000").status_code == 404
    assert client.get(f"{BASE}/campaigns/bogus").status_code == 422
    assert client.post(f"{BASE}/campaigns", json={"victims": []}).status_code == 422


def test_selftest(client: TestClient) -> None:
    assert client.get(f"{BASE}/selftest").status_code == 404
    st = client.post(
        f"{BASE}/selftest/run",
        json={"victims": ["authority"], "defences": ["v2", "v4"], "samples": 100},
    ).json()
    assert st["passed"] is True, [c for c in st["checks"] if not c["passed"]]
    assert client.get(f"{BASE}/selftest").json()["passed"] is True
