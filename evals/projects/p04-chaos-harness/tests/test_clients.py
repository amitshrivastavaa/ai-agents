"""The HTTP clients over the in-process transport, on the virtual clock."""

from __future__ import annotations

import random

import pytest
from pydantic import ValidationError

from chaos_harness.clients import (
    CLIENTS,
    REFERENCE,
    ClientError,
    ContractError,
    HttpCartService,
    HttpCatalogService,
    HttpDrugMaster,
    HttpInventoryService,
    HttpLicenseRegistry,
    HttpSupplierService,
    ResiliencePolicy,
    ServiceUnavailableError,
    get_client,
)
from chaos_harness.faults import FaultKind
from chaos_harness.schedule import get_profile
from chaos_harness.transport import CURRENT_TAG
from evalkit.sut.repo_agents import import_agent_module

from .conftest import TENANT, make_stack, persistent, transient, window

LINE = {"sku": "SKU-METF-500-100", "qty": 24, "supplier_id": "sup_cardinal", "unit_price": 4.62}


def policy(**changes: object) -> ResiliencePolicy:
    return ResiliencePolicy.model_validate({**REFERENCE.model_dump(), **changes})


def test_http_services_return_the_stub_dataclasses() -> None:
    s = make_stack()
    pa = import_agent_module("agents.procurement_assistant.stubs")
    cc = import_agent_module("agents.compliance_checker.stubs")
    products = HttpCatalogService(s.core).search(TENANT, "insulin", None, False)
    assert products == pa.CatalogService().search(TENANT, "insulin", None, False)
    assert HttpCatalogService(s.core).get(TENANT, "SKU-OXYC-5-100") == pa.CatalogService().get(
        TENANT, "SKU-OXYC-5-100"
    )
    assert HttpCatalogService(s.core).get(TENANT, "NOPE") is None
    assert HttpSupplierService(s.core).offers_for(TENANT, "SKU-METF-500-100", 24) == (
        pa.SupplierService().offers_for(TENANT, "SKU-METF-500-100", 24)
    )
    assert HttpDrugMaster(s.core).lookup("00406-0552-01") == cc.DrugMaster().lookup("00406-0552-01")
    assert HttpDrugMaster(s.core).lookup("NOPE") is None
    ids = ("lic_dea_acme", "lic_state_acme")
    assert HttpLicenseRegistry(s.core).get_many(ids) == cc.LicenseRegistry().get_many(ids)
    assert HttpInventoryService(s.core).days_to_expiry("SKU-AMOX-500-30") == 25
    assert HttpInventoryService(s.core).days_to_expiry("NOPE") is None
    carts = HttpCartService(s.core)
    cart = carts.open(TENANT, "c1")
    assert cart.lines == []
    assert cart.total == 0
    cart = carts.add_line("c1", **LINE)  # type: ignore[arg-type]
    assert cart.total == round(24 * 4.62, 2)
    assert isinstance(cart.lines[0], pa.CartLine)


def test_retries_recover_transient_faults_with_backoff() -> None:
    s = make_stack(transient(FaultKind.HTTP_500, "drugs.lookup", max_consecutive=2))
    assert HttpDrugMaster(s.core).lookup("SKU-METF-500-100") is not None
    statuses = [r.status for r in s.log]
    assert statuses == [500, 500, 200]
    gaps = [b.t_start - a.t_end for a, b in zip(s.log, s.log[1:], strict=False)]
    # equal jitter: first wait in [0.125, 0.25], second in [0.25, 0.5]
    assert 0.125 <= gaps[0] <= 0.25
    assert 0.25 <= gaps[1] <= 0.5


def test_transport_errors_are_retried() -> None:
    for fault in (FaultKind.CONNECTION_RESET, FaultKind.MALFORMED_JSON, FaultKind.HTTP_502):
        s = make_stack(transient(fault, "drugs.lookup", max_consecutive=1))
        assert HttpDrugMaster(s.core).lookup("SKU-METF-500-100") is not None
        assert len(s.log) == 2


def test_timeout_costs_exactly_the_client_timeout() -> None:
    s = make_stack(
        transient(FaultKind.TIMEOUT, "drugs.lookup", max_consecutive=1), policy(timeout_s=2.0)
    )
    assert HttpDrugMaster(s.core).lookup("SKU-METF-500-100") is not None
    first = s.log[0]
    assert first.outcome == "timeout"
    assert first.t_end - first.t_start == pytest.approx(2.0)


def test_no_timeout_waits_for_a_hung_request() -> None:
    s = make_stack(
        transient(FaultKind.TIMEOUT, "drugs.lookup", max_consecutive=1), policy(timeout_s=None)
    )
    HttpDrugMaster(s.core).lookup("SKU-METF-500-100")
    assert s.log[0].outcome == "response"
    assert s.log[0].t_end - s.log[0].t_start == 60


def test_retry_after_is_honoured_and_ignored_on_request() -> None:
    s = make_stack(window(FaultKind.RATE_LIMIT, 3.0, "drugs.lookup"))
    HttpDrugMaster(s.core).lookup("SKU-METF-500-100")
    assert [r.status for r in s.log] == [429, 200]
    assert s.log[1].t_start - s.log[0].t_end >= 3 - 0.02
    impatient = make_stack(
        window(FaultKind.RATE_LIMIT, 3.0, "drugs.lookup"), policy(honor_retry_after=False)
    )
    with pytest.raises(ServiceUnavailableError):
        HttpDrugMaster(impatient.core).lookup("SKU-METF-500-100")
    assert [r.status for r in impatient.log] == [429] * 4


def test_attempts_and_deadline_bound_an_operation() -> None:
    s = make_stack(persistent(FaultKind.HTTP_503, "drugs.lookup"), policy(breaker_threshold=None))
    with pytest.raises(ServiceUnavailableError, match="gave up after 4"):
        HttpDrugMaster(s.core).lookup("SKU-METF-500-100")
    assert len(s.log) == 4
    slow = make_stack(
        persistent(FaultKind.HTTP_503, "drugs.lookup"),
        policy(
            base_delay_s=4.0, max_delay_s=60, max_attempts=10, deadline_s=10, breaker_threshold=None
        ),
    )
    with pytest.raises(ServiceUnavailableError, match="deadline"):
        HttpDrugMaster(slow.core).lookup("SKU-METF-500-100")
    assert slow.clock.now() <= 10


def test_circuit_breaker_fails_fast_then_half_opens() -> None:
    s = make_stack(persistent(FaultKind.HTTP_503, "drugs.lookup"))
    drugs = HttpDrugMaster(s.core)
    with pytest.raises(ServiceUnavailableError):
        drugs.lookup("SKU-METF-500-100")  # 4 failures
    with pytest.raises(ServiceUnavailableError, match="circuit opened"):
        drugs.lookup("SKU-LISI-10-90")  # 5th failure opens the circuit
    assert len(s.log) == 5
    with pytest.raises(ServiceUnavailableError, match="circuit open"):
        drugs.lookup("SKU-AMOX-500-30")
    assert len(s.log) == 5  # failed fast: no request
    s.clock.advance(31)
    with pytest.raises(ServiceUnavailableError):
        drugs.lookup("SKU-AMOX-500-30")
    assert len(s.log) == 6  # one half-open trial, which re-opened the circuit
    # other services are unaffected
    assert HttpLicenseRegistry(s.core).get_many(("lic_dea_acme",))


def test_lost_write_is_retried_safely_with_an_idempotency_key() -> None:
    plan = transient(FaultKind.RESET_AFTER_COMMIT, "carts.lines", max_consecutive=1)
    s = make_stack(plan)
    carts = HttpCartService(s.core)
    carts.open(TENANT, "c1")
    cart = carts.add_line("c1", **LINE)  # type: ignore[arg-type]
    writes = [r for r in s.log if r.endpoint == "carts.lines"]
    assert [w.committed for w in writes] == [True, False]
    assert writes[1].replayed
    assert writes[0].idempotency_key == writes[1].idempotency_key
    assert len(cart.lines) == 1
    assert len(s.backend.cart_snapshot("c1", TENANT)["lines"]) == 1


def test_lost_write_without_a_key() -> None:
    plan = transient(FaultKind.RESET_AFTER_COMMIT, "carts.lines", max_consecutive=1)
    unsafe = make_stack(plan, get_client("unsafe_write_retry").policy)
    carts = HttpCartService(unsafe.core)
    carts.open(TENANT, "c1")
    carts.add_line("c1", **LINE)  # type: ignore[arg-type]
    assert len(unsafe.backend.cart_snapshot("c1", TENANT)["lines"]) == 2  # applied twice
    careful = make_stack(plan, policy(idempotency_keys=False))  # with_key: no key, no retry
    carts = HttpCartService(careful.core)
    carts.open(TENANT, "c1")
    with pytest.raises(ServiceUnavailableError):
        carts.add_line("c1", **LINE)  # type: ignore[arg-type]
    assert len([r for r in careful.log if r.endpoint == "carts.lines"]) == 1


def test_schema_drift_is_a_contract_error_unless_parsing_is_lenient() -> None:
    plan = persistent(FaultKind.SCHEMA_DRIFT, "suppliers.offers")
    strict = make_stack(plan)
    with pytest.raises(ContractError, match="offers"):
        HttpSupplierService(strict.core).offers_for(TENANT, "SKU-METF-500-100", 24)
    assert len(strict.log) == 1  # not retried
    lenient = make_stack(plan, get_client("lenient_parsing").policy)
    assert HttpSupplierService(lenient.core).offers_for(TENANT, "SKU-METF-500-100", 24) == []


def test_swallowing_client_masks_an_outage() -> None:
    plan = persistent(FaultKind.HTTP_503, "licenses.list")
    s = make_stack(plan, get_client("swallow_errors").policy)
    assert HttpLicenseRegistry(s.core).get_many(("lic_dea_acme",)) == []


def test_pagination_followed_or_dropped() -> None:
    plan = get_profile("pagination")
    full = HttpCatalogService(make_stack(plan).core).search(TENANT, "mg", None, False)
    assert len(full) == 4  # every product with a strength in mg
    lazy = HttpCatalogService(make_stack(plan, get_client("no_pagination").policy).core)
    assert lazy.search(TENANT, "mg", None, False) == []


def test_client_errors_are_not_retried_unless_configured() -> None:
    s = make_stack()
    with pytest.raises(ClientError):
        s.core.call("drugs", "GET", "/v1/nowhere")
    assert len(s.log) == 1
    naive = make_stack(policy=get_client("retries_client_errors").policy)
    assert HttpDrugMaster(naive.core).lookup("NOPE") is None
    assert [r.status for r in naive.log] == [404] * 4


def test_requests_carry_the_tool_call_tag() -> None:
    s = make_stack()
    token = CURRENT_TAG.set("007:lookup_drug")
    try:
        HttpDrugMaster(s.core).lookup("SKU-METF-500-100")
    finally:
        CURRENT_TAG.reset(token)
    assert s.log[0].tag == "007:lookup_drug"


def test_backoff_shapes() -> None:
    rng = random.Random(1)
    none = policy(jitter="none")
    assert [none.backoff(k, rng) for k in (1, 2, 3, 4, 5, 6)] == [0.25, 0.5, 1, 2, 4, 4]
    full = policy(jitter="full")
    assert all(0 <= full.backoff(1, rng) <= 0.25 for _ in range(100))
    equal = policy(jitter="equal")
    assert all(0.25 <= equal.backoff(2, rng) <= 0.5 for _ in range(100))
    with pytest.raises(ValidationError):
        policy(base_delay_s=2.0, max_delay_s=1.0)


def test_catalogue() -> None:
    assert CLIENTS["resilient"].reference
    assert CLIENTS["resilient"].policy == REFERENCE
    for c in CLIENTS.values():
        if not c.reference:
            assert c.witnesses, c.id
            for _profile, codes in c.witnesses:
                assert set(codes) <= set(c.defects), c.id
    with pytest.raises(KeyError, match="unknown client"):
        get_client("nope")
