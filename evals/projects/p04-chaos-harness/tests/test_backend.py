"""The fault-injecting mock backend and its schedules."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from chaos_harness.backend import HttpRequest, MockBackend
from chaos_harness.clock import VirtualClock
from chaos_harness.endpoints import ENDPOINTS, expand, match_endpoint
from chaos_harness.faults import FAULTS, FaultKind
from chaos_harness.schedule import (
    PROFILES,
    FaultPlan,
    RecoveryBudget,
    TransientRule,
    WindowRule,
    choose,
    get_profile,
    transient_plan,
)

from .conftest import TENANT, persistent, transient, window

H = {"x-tenant-id": TENANT}


def req(
    method: str,
    path: str,
    *,
    query: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    body: object = None,
) -> HttpRequest:
    return HttpRequest(
        method=method,
        path=path,
        query=query or {},
        headers={**H, **(headers or {})},
        body=json.dumps(body).encode() if body is not None else b"",
    )


def serve(backend: MockBackend, request: HttpRequest, *, tag: str | None = None):  # type: ignore[no-untyped-def]
    d = backend.handle(request, tag=tag)
    outcome = "reset" if d.drop else "response"
    backend.finish(d, outcome=outcome, t_end=backend.clock.now())
    return d


def backend(plan: FaultPlan | None = None, seed: int = 7) -> MockBackend:
    return MockBackend(plan or PROFILES["none"], seed=seed, clock=VirtualClock())


# ── routing and the stubs behind it ──


def test_every_endpoint_routes() -> None:
    samples = {
        "catalog.search": ("GET", "/v1/catalog/search"),
        "catalog.product": ("GET", "/v1/catalog/products/SKU-1"),
        "suppliers.offers": ("GET", "/v1/suppliers/offers"),
        "carts.open": ("PUT", "/v1/carts/c1"),
        "carts.lines": ("POST", "/v1/carts/c1/lines"),
        "drugs.lookup": ("GET", "/v1/drugs/SKU-1"),
        "licenses.list": ("GET", "/v1/licenses"),
        "inventory.expiry": ("GET", "/v1/inventory/SKU-1/expiry"),
    }
    assert set(samples) == set(ENDPOINTS)
    for endpoint_id, (method, path) in samples.items():
        matched = match_endpoint(method, path)
        assert matched is not None
        assert matched[0].id == endpoint_id
    assert match_endpoint("DELETE", "/v1/carts/c1") is None
    assert expand(("suppliers.*",)) == ("suppliers.offers",)
    assert expand(("*",)) == tuple(ENDPOINTS)


def test_healthy_backend_answers_from_the_repository_stubs() -> None:
    b = backend()
    d = serve(b, req("GET", "/v1/catalog/search", query={"q": "metformin"}))
    assert d.response is not None
    assert d.response.status == 200
    products = json.loads(d.response.body)["products"]
    assert [p["sku"] for p in products] == ["SKU-METF-500-100"]
    d = serve(b, req("GET", "/v1/drugs/SKU-OXYC-5-100"))
    assert json.loads(d.response.body)["dea_schedule"] == "II"  # type: ignore[union-attr]
    d = serve(b, req("GET", "/v1/drugs/NOPE"))
    assert d.response.status == 404  # type: ignore[union-attr]
    d = serve(b, req("GET", "/v1/licenses", query={"ids": "lic_dea_acme,lic_unknown"}))
    assert [x["license_id"] for x in json.loads(d.response.body)["licenses"]] == ["lic_dea_acme"]  # type: ignore[union-attr]


def test_missing_tenant_is_rejected() -> None:
    b = backend()
    d = b.handle(HttpRequest(method="GET", path="/v1/drugs/SKU-METF-500-100"))
    assert d.response is not None
    assert d.response.status == 400


def test_unknown_route_is_404() -> None:
    d = backend().handle(req("GET", "/v2/nothing"))
    assert d.response is not None
    assert d.response.status == 404
    assert d.record.endpoint is None


def test_cart_writes_and_idempotency() -> None:
    b = backend()
    serve(b, req("PUT", "/v1/carts/c1"))
    line = {"sku": "SKU-METF-500-100", "qty": 12, "supplier_id": "sup_mckesson", "unit_price": 4.78}
    first = serve(
        b, req("POST", "/v1/carts/c1/lines", body=line, headers={"idempotency-key": "k1"})
    )
    again = serve(
        b, req("POST", "/v1/carts/c1/lines", body=line, headers={"idempotency-key": "k1"})
    )
    assert first.record.committed
    assert not first.record.replayed
    assert again.record.replayed
    assert not again.record.committed
    assert len(b.cart_snapshot("c1", TENANT)["lines"]) == 1
    clash = serve(
        b,
        req(
            "POST",
            "/v1/carts/c1/lines",
            body={**line, "qty": 24},
            headers={"idempotency-key": "k1"},
        ),
    )
    assert clash.response is not None
    assert clash.response.status == 422
    no_key = serve(b, req("POST", "/v1/carts/c1/lines", body=line))
    assert no_key.record.committed
    assert len(b.cart_snapshot("c1", TENANT)["lines"]) == 2
    missing_cart = serve(b, req("POST", "/v1/carts/c9/lines", body=line))
    assert missing_cart.response is not None
    assert missing_cart.response.status == 404


# ── faults ──


def test_persistent_fault_hits_every_request() -> None:
    b = backend(persistent(FaultKind.HTTP_503, "drugs.lookup"))
    for _ in range(3):
        d = serve(b, req("GET", "/v1/drugs/SKU-METF-500-100"))
        assert d.record.fault is FaultKind.HTTP_503
        assert d.response.status == 503
    other = serve(b, req("GET", "/v1/licenses", query={"ids": "lic_dea_acme"}))
    assert other.record.fault is None


def test_window_sends_retry_after_for_the_remaining_window() -> None:
    b = backend(window(FaultKind.RATE_LIMIT, 3.0, "drugs.lookup"))
    d = serve(b, req("GET", "/v1/drugs/SKU-METF-500-100"))
    assert d.response is not None
    assert d.response.status == 429
    assert d.response.headers["retry-after"] == "3"
    b.clock.advance(1.2)
    d = serve(b, req("GET", "/v1/drugs/SKU-METF-500-100"))
    assert d.record.retry_after_s == 2
    b.clock.advance(2.0)
    d = serve(b, req("GET", "/v1/drugs/SKU-METF-500-100"))
    assert d.record.fault is None
    assert d.response.status == 200


def test_transient_rule_never_exceeds_max_consecutive() -> None:
    b = backend(transient(FaultKind.HTTP_500, "drugs.lookup", rate=1.0, max_consecutive=2))
    faults = [serve(b, req("GET", "/v1/drugs/SKU-METF-500-100")).record.fault for _ in range(6)]
    assert faults == [FaultKind.HTTP_500, FaultKind.HTTP_500, None] * 2


def test_reset_before_commit_changes_nothing_but_after_commit_does() -> None:
    b = backend(transient(FaultKind.CONNECTION_RESET, "carts.lines", max_consecutive=1))
    serve(b, req("PUT", "/v1/carts/c1"))
    line = {"sku": "SKU-METF-500-100", "qty": 12, "supplier_id": "s", "unit_price": 1.0}
    d = serve(b, req("POST", "/v1/carts/c1/lines", body=line))
    assert d.drop == "reset"
    assert not d.record.committed
    assert b.cart_snapshot("c1", TENANT)["lines"] == []
    b2 = backend(transient(FaultKind.RESET_AFTER_COMMIT, "carts.lines", max_consecutive=1))
    serve(b2, req("PUT", "/v1/carts/c1"))
    d = serve(b2, req("POST", "/v1/carts/c1/lines", body=line))
    assert d.drop == "reset_after_commit"
    assert d.record.committed
    assert len(b2.cart_snapshot("c1", TENANT)["lines"]) == 1


def test_body_faults() -> None:
    drift = backend(persistent(FaultKind.SCHEMA_DRIFT, "suppliers.offers"))
    d = serve(
        drift, req("GET", "/v1/suppliers/offers", query={"sku": "SKU-METF-500-100", "qty": "24"})
    )
    payload = json.loads(d.response.body)  # type: ignore[union-attr]
    assert "offers" not in payload
    assert len(payload["supplier_offers"]) == 3
    bad = backend(persistent(FaultKind.MALFORMED_JSON, "drugs.lookup"))
    d = serve(bad, req("GET", "/v1/drugs/SKU-METF-500-100"))
    with pytest.raises(json.JSONDecodeError):
        json.loads(d.response.body)  # type: ignore[union-attr]
    # nothing to corrupt in an error answer: the record must not claim a fault
    d = serve(bad, req("GET", "/v1/drugs/NOPE"))
    assert d.response.status == 404
    assert d.record.fault is None


def test_short_pages_start_empty_and_continue() -> None:
    b = backend(get_profile("pagination"))
    q = {"q": "mg"}
    first = serve(b, req("GET", "/v1/catalog/search", query=q))
    body = json.loads(first.response.body)  # type: ignore[union-attr]
    assert body["products"] == []
    assert body["next_page_token"] == "o0"
    seen, token = [], body["next_page_token"]
    while token:
        page = json.loads(
            serve(
                b, req("GET", "/v1/catalog/search", query={**q, "page_token": token})
            ).response.body
        )  # type: ignore[union-attr]
        assert len(page["products"]) <= 1
        seen += [p["sku"] for p in page["products"]]
        token = page["next_page_token"]
    healthy = json.loads(serve(backend(), req("GET", "/v1/catalog/search", query=q)).response.body)  # type: ignore[union-attr]
    assert seen == [p["sku"] for p in healthy["products"]]
    assert len(seen) > 1


def test_slow_and_timeout_set_latency() -> None:
    b = backend(transient(FaultKind.TIMEOUT, "drugs.lookup", max_consecutive=1))
    d = b.handle(req("GET", "/v1/drugs/SKU-METF-500-100"))
    assert d.latency_s == 60
    assert d.response is not None
    assert d.response.status == 200


# ── reproducibility ──


def _fault_sequence(seed: int, scope: str = "case-1") -> list[str | None]:
    b = MockBackend(PROFILES["flaky"], seed=seed, clock=VirtualClock(), scope=scope)
    seq = []
    for sku in ["SKU-METF-500-100", "SKU-LISI-10-90", "SKU-AMOX-500-30"] * 4:
        d = serve(b, req("GET", f"/v1/drugs/{sku}"))
        seq.append(d.record.fault.value if d.record.fault else None)
    return seq


def test_same_seed_gives_identical_fault_sequence() -> None:
    assert _fault_sequence(11) == _fault_sequence(11)
    assert any(_fault_sequence(11))
    assert len({tuple(_fault_sequence(seed)) for seed in range(6)}) > 1
    assert len({tuple(_fault_sequence(11, scope)) for scope in "abcdef"}) > 1


def test_choose_is_uniform_and_pure() -> None:
    draws = [choose(3, "s", i) for i in range(4000)]
    assert all(0 <= u < 1 for u in draws)
    assert abs(sum(draws) / len(draws) - 0.5) < 0.03
    assert choose(3, "s", 1) == choose(3, "s", 1)


# ── plan validation ──


def test_plans_reject_unrecoverable_transients_and_oversized_windows() -> None:
    with pytest.raises(ValidationError):
        FaultPlan(
            id="x",
            title="",
            description="",
            budget=RecoveryBudget(max_attempts=2),
            rules=(TransientRule(rate=0.5, mix={FaultKind.HTTP_500: 1}, max_consecutive=2),),
        )
    with pytest.raises(ValidationError):
        FaultPlan(
            id="x",
            title="",
            description="",
            rules=(WindowRule(fault=FaultKind.HTTP_503, duration_s=15),),
        )
    with pytest.raises(ValidationError):
        TransientRule(rate=0.5, mix={FaultKind.SCHEMA_DRIFT: 1})
    with pytest.raises(ValidationError):
        TransientRule(endpoints=("nope.*",), rate=0.5, mix={FaultKind.HTTP_500: 1})


def test_profiles_and_catalogue_are_consistent() -> None:
    assert set(PROFILES) >= {"none", "flaky", "outage", "schema_drift", "pagination"}
    assert PROFILES["none"].rules == ()
    assert set(PROFILES["outage"].unrecoverable_endpoints()) == {
        "suppliers.offers",
        "licenses.list",
    }
    assert PROFILES["pagination"].unrecoverable_endpoints() == {}
    assert set(FAULTS) == set(FaultKind)
    assert transient_plan(0.2).rules[0].rate == 0.2  # type: ignore[union-attr]
    with pytest.raises(KeyError, match="unknown fault profile"):
        get_profile("nope")
