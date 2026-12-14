"""Project 06 endpoints, against the packaged goldens and a temp data dir."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evalkit.config import Settings
from evals_api.deps import get_settings
from evals_api.main import create_app
from regression_gate.gate import Decision
from regression_gate.selftest import GateSelfTest, save_selftest

BASE = "/api/v1/regression-gate"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path, database_url=f"sqlite:///{tmp_path / 'api.db'}", env="test")


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


def test_golden_policy_and_mutations(client: TestClient) -> None:
    golden = client.get(f"{BASE}/golden").json()
    assert golden["manifest"]["n_cases"] == 280
    assert golden["grader_drift"] == []
    assert sum(s["cases"] for s in golden["strata"]) == 280
    assert golden["tags"]["controlled"] == sum(s["critical"] for s in golden["strata"])
    policy = client.get(f"{BASE}/policy").json()
    assert policy["policy"]["rules"][0] == {
        "metric": "tool_call_accuracy",
        "max_drop": 0.02,
        "action": "block",
    }
    assert "tool_call_accuracy" in policy["metric_labels"]
    assert "tool_result" in policy["divergence_help"]
    mutations = client.get(f"{BASE}/mutations").json()
    loop = next(m for m in mutations if m["id"] == "loop_budget")
    assert loop["expected"] == "block"
    assert loop["files"] == ["lib/llm.py"]


def test_run_list_and_inspect_a_check(client: TestClient) -> None:
    assert client.get(f"{BASE}/checks").json() == []
    report = client.post(f"{BASE}/checks/run", json={"label": "pr-9"}).json()
    assert report["decision"] == Decision.PASS.value
    assert report["comparison"]["n_paired"] == 280
    check_id = report["check_id"]
    (listed,) = client.get(f"{BASE}/checks").json()
    assert listed["check_id"] == check_id
    assert listed["label"] == "pr-9"
    assert client.get(f"{BASE}/checks/{check_id}").json()["headline"] == report["headline"]

    assert client.get(f"{BASE}/checks/{check_id}/cases").json() == [], "nothing changed"
    rows = client.get(f"{BASE}/checks/{check_id}/cases", params={"only": "all"}).json()
    assert len(rows) == 280
    assert all(
        r["baseline_pass"] and r["candidate_pass"] and not r["behavior_changed"] for r in rows
    )
    critical = next(r for r in rows if r["critical"])

    detail = client.get(f"{BASE}/checks/{check_id}/cases/{critical['case_id']}").json()
    assert detail["change"] is None
    assert detail["critical"]
    assert detail["recorded_turns"] >= 1
    assert detail["golden"]["explanation"]["grade"]["verdict"] == "pass"
    assert detail["candidate"]["trajectory"]["steps"]
    assert detail["candidate"]["outcome"]["digest"] == detail["golden"]["outcome"]["digest"]


def test_threshold_and_validation(client: TestClient) -> None:
    report = client.post(f"{BASE}/checks/run", json={"threshold": 0.05, "strict": True}).json()
    assert report["policy"]["rules"][0]["max_drop"] == 0.05
    assert report["policy"]["strict"] is True
    assert client.post(f"{BASE}/checks/run", json={"threshold": 2}).status_code == 422
    assert client.post(f"{BASE}/checks/run", json={"repeats": 9}).status_code == 422


def test_not_found_and_path_validation(client: TestClient) -> None:
    assert client.get(f"{BASE}/checks/p06-000000000000").status_code == 404
    assert client.get(f"{BASE}/checks/..%2F..%2Fetc").status_code in (404, 422)
    assert client.get(f"{BASE}/checks/not-a-check").status_code == 422
    assert client.get(f"{BASE}/selftest").status_code == 404


def test_saved_selftest_is_served(client: TestClient, settings: Settings) -> None:
    report = GateSelfTest.model_validate(
        {
            "created_at": "2026-12-14T00:00:00Z",
            "golden_fingerprint": None,
            "passed": True,
            "results": [],
        }
    )
    save_selftest(report, settings.data_dir)
    assert client.get(f"{BASE}/selftest").json()["passed"] is True
