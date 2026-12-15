"""``chaos-harness serve``: the backend over a real socket, in wall-clock time."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator

import httpx
import pytest
import uvicorn

from chaos_harness.clients import (
    REFERENCE,
    HttpCartService,
    HttpDrugMaster,
    ResilientHttp,
    ServiceUnavailableError,
)
from chaos_harness.clock import WallClock
from chaos_harness.faults import FaultKind
from chaos_harness.schedule import FaultPlan, PersistentRule, TransientRule
from chaos_harness.server import ChaosServer

PLAN = FaultPlan(
    id="served",
    title="",
    description="",
    rules=(
        PersistentRule(endpoints=("licenses.list",), fault=FaultKind.HTTP_503),
        TransientRule(
            endpoints=("carts.lines",),
            rate=1.0,
            mix={FaultKind.RESET_AFTER_COMMIT: 1.0},
            max_consecutive=1,
        ),
    ),
)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def server() -> Iterator[tuple[str, ChaosServer]]:
    app = ChaosServer(PLAN, seed=3)
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not srv.started:
        if time.monotonic() > deadline:
            raise RuntimeError("server did not start")
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}", app
    srv.should_exit = True
    thread.join(timeout=5)


def core(base: str, http: httpx.Client) -> ResilientHttp:
    policy = REFERENCE.model_copy(update={"base_delay_s": 0.01, "max_delay_s": 0.02})
    return ResilientHttp(http, tenant_id="t_acme", policy=policy, clock=WallClock(), seed=1)


def test_admin_surface(server: tuple[str, ChaosServer]) -> None:
    base, _ = server
    with httpx.Client(base_url=base) as http:
        assert http.get("/__chaos/health").json() == {"status": "ok", "plan": "served", "seed": 3}
        assert http.get("/__chaos/plan").json()["id"] == "served"
        assert http.post("/__chaos/reset").json() == {"status": "reset"}
        assert http.get("/__chaos/log").json() == {"records": []}
        assert http.get("/__chaos/nope").status_code == 404


def test_real_http_faults_and_recovery(server: tuple[str, ChaosServer]) -> None:
    base, app = server
    with httpx.Client(base_url=base) as http:
        http.post("/__chaos/reset")
        c = core(base, http)
        assert HttpDrugMaster(c).lookup("SKU-OXYC-5-100").dea_schedule == "II"
        r = http.get(
            "/v1/licenses", params={"ids": "lic_dea_acme"}, headers={"x-tenant-id": "t_acme"}
        )
        assert r.status_code == 503
        with pytest.raises(ServiceUnavailableError):
            c.call("licenses", "GET", "/v1/licenses", params={"ids": "lic_dea_acme"})
        # a lost response over a real socket, recovered by the idempotency key
        carts = HttpCartService(c)
        carts.open("t_acme", "c1")
        cart = carts.add_line("c1", "SKU-METF-500-100", 24, "sup_cardinal", 4.62)
        assert len(cart.lines) == 1
        log = http.get("/__chaos/log").json()["records"]
        writes = [x for x in log if x["endpoint"] == "carts.lines"]
        assert [w["outcome"] for w in writes] == ["reset", "response"]
        assert writes[1]["replayed"] is True
        assert len(app.backend.cart_snapshot("c1", "t_acme")["lines"]) == 1
