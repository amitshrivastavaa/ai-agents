"""FastAPI application factory."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from evalkit import __version__
from evalkit.config import Settings, get_settings
from evalkit.logging import configure_logging
from evals_api.routers import (
    chaos_harness,
    disagreement_miner,
    exec_sandbox,
    finops_pareto,
    framework_teardown,
    golden,
    health,
    judge_panel,
    memory_eval,
    projects,
    redteam_fuzzer,
    regression_gate,
    runs,
    shadow_eval,
    trajectory,
)

API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)
    app = FastAPI(
        title="Agent Eval Platform API",
        version=__version__,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.api_cors_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["*"],
    )
    for r in (
        health.router,
        projects.router,
        runs.router,
        golden.router,
        trajectory.router,
        judge_panel.router,
        regression_gate.router,
        chaos_harness.router,
        memory_eval.router,
        redteam_fuzzer.router,
        exec_sandbox.router,
        disagreement_miner.router,
        finops_pareto.router,
        shadow_eval.router,
        framework_teardown.router,
    ):
        app.include_router(r, prefix=API_PREFIX)
    return app


def run() -> None:
    import uvicorn

    uvicorn.run("evals_api.main:create_app", factory=True, host="127.0.0.1", port=8000)
