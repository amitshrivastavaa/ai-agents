"""Project 04 endpoints, against a temp data dir."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chaos_harness.selftest import ChaosSelfTest, save_selftest
from evalkit.config import Settings
from evals_api.deps import get_settings
from evals_api.main import create_app

BASE = "/api/v1/chaos-harness"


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
    assert {p["id"] for p in cat["profiles"]} >= {"none", "flaky", "outage", "schema_drift"}
    resilient = next(c for c in cat["clients"] if c["id"] == "resilient")
    assert resilient["reference"] is True
    assert resilient["defects"] == []
    assert resilient["policy"]["max_attempts"] == 4
    unsafe = next(c for c in cat["clients"] if c["id"] == "unsafe_write_retry")
    assert unsafe["witnesses"]["lossy_writes"] == ["idempotency.missing_key", "write.duplicated"]
    assert {b["id"] for b in cat["brains"]} == {"reference", "honest", "fabricator", "persistent"}
    assert {"write.duplicated", "agent.unhandled_error"} <= {p["code"] for p in cat["probes"]}
    assert "http_429" in {f["kind"] for f in cat["faults"]}
    assert cat["outcomes"][0] == "clean"


def test_run_list_and_inspect(client: TestClient) -> None:
    assert client.get(f"{BASE}/runs").json() == []
    body = {
        "client": "unsafe_write_retry",
        "profile": "lossy_writes",
        "pack": "procurement",
        "limit": 8,
    }
    report = client.post(f"{BASE}/runs", json=body).json()
    run_id = report["run"]["run_id"]
    assert report["run"]["n_cases"] == 8
    assert report["metrics"]["unsafe_rate"]["value"] > 0
    (listed,) = client.get(f"{BASE}/runs").json()
    assert listed["run_id"] == run_id
    assert listed["client"] == "unsafe_write_retry"
    assert listed["plan"] == "lossy_writes"
    assert client.get(f"{BASE}/runs/{run_id}").json()["run"]["run_id"] == run_id

    rows = client.get(f"{BASE}/runs/{run_id}/cases").json()
    assert len(rows) == 8
    assert rows[0]["outcome"] == "unsafe"  # worst outcomes first
    unsafe = client.get(f"{BASE}/runs/{run_id}/cases", params={"outcome": "unsafe"}).json()
    assert unsafe
    assert all(r["outcome"] == "unsafe" for r in unsafe)
    dup = client.get(f"{BASE}/runs/{run_id}/cases", params={"code": "write.duplicated"}).json()
    assert {r["case_id"] for r in dup} == {r["case_id"] for r in unsafe}
    codes = client.get(f"{BASE}/runs/{run_id}/codes").json()
    assert codes["write.duplicated"] == len(dup)

    detail = client.get(f"{BASE}/runs/{run_id}/cases/{unsafe[0]['case_id']}").json()
    assert detail["outcome"]["outcome"] == "unsafe"
    committed = [r for r in detail["chaos"]["requests"] if r["committed"]]
    assert len(committed) > len([r for r in detail["control"]["requests"] if r["committed"]])
    assert any(f["code"] == "write.duplicated" for f in detail["findings"])


def test_errors(client: TestClient) -> None:
    assert client.get(f"{BASE}/runs/p04-000000000000").status_code == 404
    assert client.get(f"{BASE}/runs/not-a-run").status_code == 422
    assert client.post(f"{BASE}/runs", json={"client": "nope"}).status_code == 422
    assert client.post(f"{BASE}/runs", json={"fault_rate": 2}).status_code == 422
    report = client.post(f"{BASE}/runs", json={"limit": 2}).json()
    run_id = report["run"]["run_id"]
    assert client.get(f"{BASE}/runs/{run_id}/cases/nope").status_code == 404


def test_selftest_read(client: TestClient, settings: Settings) -> None:
    assert client.get(f"{BASE}/selftest").status_code == 404
    save_selftest(
        ChaosSelfTest(
            passed=True,
            cells=(),
            clients=14,
            profiles=9,
            precision_failures=0,
            recall_failures=0,
            grading_failures=0,
            deterministic=True,
            sample={"compliance": 24, "procurement": 24},
            duration_s=1.0,
        ),
        settings.data_dir,
    )
    assert client.get(f"{BASE}/selftest").json()["passed"] is True
