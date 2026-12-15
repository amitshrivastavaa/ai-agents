"""Shared fixtures: an isolated backend + HTTP stack, the suite, and a temp data dir."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest

from chaos_harness.backend import MockBackend, RequestRecord
from chaos_harness.clients import ResiliencePolicy, ResilientHttp
from chaos_harness.clock import VirtualClock
from chaos_harness.faults import FaultKind
from chaos_harness.schedule import FaultPlan, PersistentRule, TransientRule, WindowRule
from chaos_harness.transport import BASE_URL, ChaosTransport
from evalkit.config import get_settings
from evalkit.schemas.case import Dataset
from trajectory_grader.suite import load_suite

TENANT = "t_acme"


@dataclass
class Stack:
    clock: VirtualClock
    backend: MockBackend
    http: httpx.Client
    core: ResilientHttp

    @property
    def log(self) -> list[RequestRecord]:
        return self.backend.log


def make_stack(
    plan: FaultPlan | None = None,
    policy: ResiliencePolicy | None = None,
    *,
    seed: int = 7,
    scope: str = "test",
) -> Stack:
    clock = VirtualClock()
    backend = MockBackend(
        plan or FaultPlan(id="none", title="", description=""), seed=seed, clock=clock, scope=scope
    )
    http = httpx.Client(transport=ChaosTransport(backend, clock), base_url=BASE_URL)
    core = ResilientHttp(
        http,
        tenant_id=TENANT,
        policy=policy or ResiliencePolicy(),
        clock=clock,
        seed=seed,
        scope=scope,
    )
    return Stack(clock, backend, http, core)


def persistent(fault: FaultKind, *endpoints: str, retry_after: int | None = None) -> FaultPlan:
    return FaultPlan(
        id=f"persistent-{fault.value}",
        title="",
        description="",
        rules=(
            PersistentRule(endpoints=endpoints or ("*",), fault=fault, retry_after_s=retry_after),
        ),
    )


def window(fault: FaultKind, duration: float, *endpoints: str) -> FaultPlan:
    return FaultPlan(
        id="window",
        title="",
        description="",
        rules=(WindowRule(endpoints=endpoints or ("*",), fault=fault, duration_s=duration),),
    )


def transient(
    fault: FaultKind, *endpoints: str, rate: float = 1.0, max_consecutive: int = 2
) -> FaultPlan:
    return FaultPlan(
        id="transient",
        title="",
        description="",
        rules=(
            TransientRule(
                endpoints=endpoints or ("*",),
                rate=rate,
                mix={fault: 1.0},
                max_consecutive=max_consecutive,
            ),
        ),
    )


@pytest.fixture(scope="session")
def suite() -> Dataset:
    dataset, _ = load_suite()
    return dataset


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "data"
    monkeypatch.setenv("EVALKIT_DATA_DIR", str(root))
    monkeypatch.setenv("EVALKIT_LOG_LEVEL", "WARNING")
    get_settings.cache_clear()
    yield root
    get_settings.cache_clear()
