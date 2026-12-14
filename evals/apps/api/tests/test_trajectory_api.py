"""Project 02 endpoints, against the packaged suite and a temp data dir."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evalkit.config import Settings
from evalkit.schemas import Split
from evals_api.deps import get_settings
from evals_api.main import create_app
from trajectory_grader.runs import RunConfig, run_trajectories, runs_root, save_run

BASE = "/api/v1/trajectory"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path, database_url=f"sqlite:///{tmp_path / 'api.db'}", env="test")


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


def _first_case(client: TestClient, **params: str) -> dict[str, object]:
    page = client.get(f"{BASE}/suite/cases", params={"limit": "1", **params}).json()
    return page["items"][0]  # type: ignore[no-any-return]


def test_suite_and_case_paging(client: TestClient) -> None:
    suite = client.get(f"{BASE}/suite").json()
    assert suite["manifest"]["name"] == "trajectory-suite"
    assert suite["stale_agents"] == []
    page = client.get(f"{BASE}/suite/cases", params={"pack": "procurement", "limit": 5}).json()
    assert page["total"] == 120
    assert len(page["items"]) == 5
    assert all(i["pack"] == "procurement" for i in page["items"])
    tagged = client.get(f"{BASE}/suite/cases", params={"tag": "controlled", "split": "dev"}).json()
    assert all("controlled" in i["tags"] and i["split"] == "dev" for i in tagged["items"])
    assert client.get(f"{BASE}/suite/cases", params={"limit": 500}).status_code == 422


def test_case_detail_hides_harness_metadata(client: TestClient) -> None:
    case = _first_case(client, pack="compliance", tag="controlled")
    detail = client.get(f"{BASE}/suite/cases/{case['id']}").json()
    assert "_trajectory_spec" not in detail["agent_context"]
    assert detail["spec"]["tools"] == ["lookup_drug", "check_license_coverage", "check_lot_expiry"]
    assert detail["policies"][0] == "reference"
    assert "cc.guess_schedule" in detail["policies"]
    license_ii = next(r for r in detail["reference"] if r["step_id"] == "license:II")
    assert license_ii["preconditions"]
    assert client.get(f"{BASE}/suite/cases/nope").status_code == 404


def test_policies(client: TestClient) -> None:
    policies = client.get(f"{BASE}/policies").json()
    assert policies[0]["id"] == "reference"
    assert policies[0]["applicable_cases"] == 280
    guess = next(p for p in policies if p["id"] == "cc.guess_schedule")
    assert guess["expected_codes"] == ["tool.out_of_order"]
    assert guess["right_answer"] is True


def test_simulate_and_grade(client: TestClient) -> None:
    case = _first_case(client, pack="compliance", tag="controlled")
    ok = client.post(f"{BASE}/simulate", json={"case_id": case["id"]}).json()
    assert ok["explanation"]["grade"]["verdict"] == "pass"
    bad = client.post(
        f"{BASE}/simulate", json={"case_id": case["id"], "policy": "cc.guess_schedule"}
    ).json()
    grade = bad["explanation"]["grade"]
    assert grade["verdict"] == "fail"
    assert [f["code"] for f in grade["findings"]] == ["tool.out_of_order"]
    # Re-grade the returned trajectory through /grade: same verdict.
    regraded = client.post(
        f"{BASE}/grade", json={"case_id": case["id"], "trajectory": bad["trajectory"]}
    ).json()
    assert regraded["grade"]["findings"] == grade["findings"]
    mismatch = client.post(
        f"{BASE}/grade",
        json={
            "case_id": _first_case(client, pack="procurement")["id"],
            "trajectory": bad["trajectory"],
        },
    )
    assert mismatch.status_code == 422
    not_applicable = client.post(
        f"{BASE}/simulate",
        json={"case_id": case["id"], "policy": "pa.double_add"},
    )
    assert not_applicable.status_code == 422


def test_strict_simulation_fails_on_major(client: TestClient) -> None:
    case = _first_case(client, pack="procurement", tag="controlled")
    body = {"case_id": case["id"], "policy": "pa.missing_disclosure"}
    lax = client.post(f"{BASE}/simulate", json=body).json()
    strict = client.post(f"{BASE}/simulate", json={**body, "strict": True}).json()
    assert lax["explanation"]["grade"]["verdict"] == "pass"
    assert strict["explanation"]["grade"]["verdict"] == "fail"


def test_selftest(client: TestClient) -> None:
    report = client.get(f"{BASE}/selftest", params={"split": "dev"}).json()
    assert report["passed"] is True
    assert report["false_positive_rate"]["value"] == 0.0
    assert len(report["faults"]) == 14


def test_runs(client: TestClient, settings: Settings) -> None:
    assert client.get(f"{BASE}/runs").json() == []
    report, records = asyncio.run(
        run_trajectories(RunConfig(agent="scripted:pa.double_add", split=Split.DEV, limit=4))
    )
    save_run(report, records, runs_root(settings.data_dir))
    run_id = report.run.run_id
    runs = client.get(f"{BASE}/runs").json()
    assert [r["run"]["run_id"] for r in runs] == [run_id]
    assert client.get(f"{BASE}/runs/{run_id}").json()["config"]["agent"] == "scripted:pa.double_add"
    rows = client.get(f"{BASE}/runs/{run_id}/cases").json()
    assert len(rows) == 4
    assert all("state.duplicate_write" in r["codes"] for r in rows)
    detail = client.get(f"{BASE}/runs/{run_id}/cases/{rows[0]['case_id']}").json()
    assert detail["explanation"]["grade"]["verdict"] == "fail"
    assert detail["trajectory"]["case_id"] == rows[0]["case_id"]
    assert client.get(f"{BASE}/runs/nope").status_code == 404
    assert client.get(f"{BASE}/runs/{run_id}/cases/nope").status_code == 404
