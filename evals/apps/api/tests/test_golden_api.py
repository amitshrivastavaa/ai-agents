"""Project 01 endpoints, against the packaged release and a temp data dir."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evalkit.config import Settings
from evals_api.deps import get_settings
from evals_api.main import create_app
from golden_dataset.baseline import run_baseline, save_baseline
from golden_dataset.repository import DatasetRepository

DS = "/api/v1/golden/datasets/procurement-golden/1.0.0"


def make_client(tmp_path: Path, **overrides: object) -> TestClient:
    settings = Settings(
        data_dir=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'api.db'}",
        env="test",
        **overrides,  # type: ignore[arg-type]
    )
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return make_client(tmp_path)


def test_list_and_manifest(client: TestClient) -> None:
    datasets = client.get("/api/v1/golden/datasets").json()
    release = next(d for d in datasets if d["name"] == "procurement-golden")
    assert release["total"] == 500
    assert release["packaged"] is True
    assert release["n_strata"] == 15
    manifest = client.get(DS).json()
    assert manifest["fingerprint"] == release["fingerprint"]
    assert manifest["pii"]["residual"] == {}
    assert client.get("/api/v1/golden/datasets/procurement-golden/9.9.9").status_code == 404


def test_audit(client: TestClient) -> None:
    report = client.get(f"{DS}/audit").json()
    assert report["passed"] is True
    assert len(report["checks"]) == 10
    assert client.get(f"{DS}/audit").json() == report  # cached path


def test_case_paging_and_filters(client: TestClient) -> None:
    page = client.get(f"{DS}/cases", params={"limit": 20, "offset": 10}).json()
    assert page["total"] == 500
    assert len(page["items"]) == 20
    dosage = client.get(
        f"{DS}/cases",
        params={"category": "dosage", "difficulty": "hard", "split": "test", "limit": 200},
    ).json()
    assert dosage["total"] > 0
    assert all(
        c["strata"]["category"] == "dosage" and c["split"] == "test" for c in dosage["items"]
    )
    capped = client.get(f"{DS}/cases", params={"tag": "max_dose_cap", "limit": 200}).json()
    assert all("max_dose_cap" in c["strata"]["tags"] for c in capped["items"])
    found = client.get(f"{DS}/cases", params={"q": "gentamicin", "split": "dev"}).json()
    assert all("gentamicin" in c["input"].lower() for c in found["items"])
    assert client.get(f"{DS}/cases", params={"limit": 500}).status_code == 422


def test_holdout_is_redacted_by_default(client: TestClient, tmp_path: Path) -> None:
    holdout = client.get(f"{DS}/cases", params={"split": "holdout", "limit": 200}).json()
    assert holdout["total"] >= 100
    item = holdout["items"][0]
    assert item["redacted"] is True
    assert item["input"] is None
    assert item["expected"] is None
    assert item["context"] is None
    one = client.get(f"{DS}/cases/{item['id']}").json()
    assert one["redacted"] is True
    # Text search never matches redacted contents.
    loaded = DatasetRepository(None).load("procurement-golden", "1.0.0")
    word = next(c for c in loaded.dataset.cases if c.split.value == "holdout").input.split()[-1]
    hits = client.get(f"{DS}/cases", params={"q": word, "split": "holdout"}).json()
    assert hits["total"] == 0
    exposed = make_client(tmp_path, expose_holdout=True)
    assert exposed.get(f"{DS}/cases/{item['id']}").json()["input"]
    assert client.get(f"{DS}/cases/nope").status_code == 404


def test_tampered_dataset_is_409(tmp_path: Path) -> None:
    release = DatasetRepository(None).load("procurement-golden", "1.0.0")
    dest = tmp_path / "datasets" / "procurement-golden" / "2.0.0"
    dest.mkdir(parents=True)
    (dest / "manifest.json").write_bytes((release.ref.path / "manifest.json").read_bytes())
    (dest / "cases.jsonl").write_bytes(b"{}\n")
    client = make_client(tmp_path)
    assert client.get("/api/v1/golden/datasets/procurement-golden/2.0.0").status_code == 409


def test_baselines_and_diff(client: TestClient, tmp_path: Path) -> None:
    loaded = DatasetRepository(None).load("procurement-golden", "1.0.0")
    a = asyncio.run(run_baseline(loaded, "oracle", seed=1))
    b = asyncio.run(run_baseline(loaded, "noisy:0.2", seed=1))
    save_baseline(a, tmp_path)
    save_baseline(b, tmp_path)
    listed = client.get("/api/v1/golden/baselines", params={"dataset": "procurement-golden"}).json()
    assert {x["run_id"] for x in listed} == {a.run_id, b.run_id}
    assert "outcomes" not in listed[0]
    full = client.get(f"/api/v1/golden/baselines/{a.run_id}").json()
    assert len(full["outcomes"]) == len(a.outcomes)
    diff = client.get("/api/v1/golden/diff", params={"a": a.run_id, "b": b.run_id}).json()
    assert diff["pass_rate_a"] == 1.0
    assert len(diff["regressions"]) > 0
    assert client.get("/api/v1/golden/baselines/p01-none").status_code == 404
    assert client.get("/api/v1/golden/diff", params={"a": a.run_id, "b": "x"}).status_code == 404
