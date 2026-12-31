from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from evalkit.config import Settings
from evals_api.deps import get_settings
from evals_api.main import create_app


@pytest.fixture
def client(tmp_path) -> TestClient:  # type: ignore[no-untyped-def]
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'api.db'}", env="test")
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


def test_health(client: TestClient) -> None:
    body = client.get("/api/v1/health").json()
    assert body["status"] == "ok"
    assert set(body["providers"]) == {"anthropic", "openai", "google"}


def test_projects(client: TestClient) -> None:
    projects = client.get("/api/v1/projects").json()
    assert len(projects) == 12
    assert client.get("/api/v1/projects/judge-panel").json()["number"] == 3
    assert client.get("/api/v1/projects/nope").status_code == 404


def test_runs_empty_and_missing(client: TestClient) -> None:
    assert client.get("/api/v1/runs").json() == []
    assert client.get("/api/v1/runs/nope").status_code == 404


def test_openapi_published(client: TestClient) -> None:
    assert client.get("/api/v1/openapi.json").status_code == 200


def test_openapi_schema_names_are_unique(client: TestClient) -> None:
    """Two models with one class name get module-qualified schema names, which
    silently renames the web client's types. Keep every schema name plain."""
    schemas = client.get("/api/v1/openapi.json").json()["components"]["schemas"]
    assert [name for name in schemas if "__" in name] == []
