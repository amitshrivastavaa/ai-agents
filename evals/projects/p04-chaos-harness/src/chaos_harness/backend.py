"""The mock backend: the agents' own stub services behind a fault-injecting HTTP surface.

Requests are answered by the *repository's* stub classes
(``agents/*/stubs.py``), imported from the checkout under test, so the mock
cannot drift from the data and semantics the agents were written against.
Around them sits the fault layer: for every request it consults the
:class:`~chaos_harness.schedule.FaultPlan`, applies at most one fault, and
appends a :class:`RequestRecord` to the request log, the only evidence the
probes use.

The backend is transport-agnostic. :mod:`chaos_harness.transport` drives it
in-process on a virtual clock (harness runs); :mod:`chaos_harness.server`
serves it over real HTTP (``chaos-harness serve``).
"""

from __future__ import annotations

import json
import threading
from collections import defaultdict
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any, Literal
from urllib.parse import unquote

from chaos_harness.clock import Clock
from chaos_harness.endpoints import Endpoint, match_endpoint
from chaos_harness.faults import (
    BASE_LATENCY_S,
    FAULTS,
    HANG_LATENCY_S,
    SLOW_LATENCY_S,
    FaultKind,
)
from chaos_harness.schedule import (
    FaultPlan,
    PersistentRule,
    TransientRule,
    WindowRule,
    choose,
    pick,
)
from evalkit.hashing import canonical_json, stable_hash
from evalkit.schemas import Contract
from evalkit.sut.repo_agents import import_agent_module

TENANT_HEADER = "x-tenant-id"
IDEMPOTENCY_HEADER = "idempotency-key"
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100

DRIFT: dict[str, tuple[str, str]] = {
    "catalog.search": ("products", "results"),
    "catalog.product": ("generic_name", "name"),
    "suppliers.offers": ("offers", "supplier_offers"),
    "carts.open": ("lines", "items"),
    "carts.lines": ("lines", "items"),
    "drugs.lookup": ("dea_schedule", "schedule"),
    "licenses.list": ("licenses", "records"),
    "inventory.expiry": ("days_to_expiry", "days_until_expiry"),
}
"""The field each endpoint renames under ``schema_drift``."""

PRE_PROCESSING = frozenset(
    {
        FaultKind.HTTP_500,
        FaultKind.HTTP_502,
        FaultKind.HTTP_503,
        FaultKind.RATE_LIMIT,
        FaultKind.CONNECTION_RESET,
    }
)
"""Faults that strike before the backend handles the request (nothing is changed)."""

BODY_FAULTS = frozenset({FaultKind.SCHEMA_DRIFT, FaultKind.MALFORMED_JSON, FaultKind.PARTIAL_PAGE})
"""Faults that corrupt a successful answer's body; they cannot apply to an error answer."""

Outcome = Literal["response", "reset", "timeout"]


@dataclass(slots=True)
class HttpRequest:
    method: str
    path: str
    query: dict[str, str] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    """Lower-case header names."""
    body: bytes = b""


@dataclass(slots=True)
class HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes

    @classmethod
    def json(cls, status: int, payload: Any, headers: dict[str, str] | None = None) -> HttpResponse:
        return cls(
            status,
            {"content-type": "application/json", **(headers or {})},
            json.dumps(payload, default=str).encode(),
        )


class RequestRecord(Contract):
    """One request as the backend saw it. Timestamps are on the backend's clock."""

    seq: int
    t_start: float
    t_end: float
    method: str
    path: str
    endpoint: str | None
    signature: str
    """Same signature ⇔ same request (method, path, query, body; not headers)."""
    occurrence: int
    """How many earlier requests had this signature."""
    tag: str | None = None
    """Harness label of the agent tool call that issued the request."""
    tenant: str | None = None
    idempotency_key: str | None = None
    fault: FaultKind | None = None
    rule: int | None = None
    status: int | None = None
    outcome: Outcome = "response"
    retry_after_s: int | None = None
    committed: bool = False
    """A write was applied by this request."""
    replayed: bool = False
    """A write was answered from the idempotency store, not applied again."""
    page_token: str | None = None
    next_page_token: str | None = None


@dataclass(slots=True)
class Delivery:
    """What the transport must do with a request the backend handled."""

    record: RequestRecord
    response: HttpResponse | None
    latency_s: float
    drop: Literal["reset", "reset_after_commit"] | None = None


@dataclass(slots=True)
class _Decision:
    fault: FaultKind | None = None
    rule: int | None = None
    retry_after: int | None = None


class _Services:
    """Fresh instances of the repository's stub services (one cart store per backend)."""

    def __init__(self) -> None:
        pa = import_agent_module("agents.procurement_assistant.stubs")
        cc = import_agent_module("agents.compliance_checker.stubs")
        self.catalog = pa.CatalogService()
        self.suppliers = pa.SupplierService()
        self.carts = pa.CartService()
        self.drugs = cc.DrugMaster()
        self.licenses = cc.LicenseRegistry()
        self.inventory = cc.InventoryService()


def serialize_cart(cart: Any) -> dict[str, Any]:
    return {
        "cart_id": cart.cart_id,
        "tenant_id": cart.tenant_id,
        "lines": [asdict(line) for line in cart.lines],
        "total": cart.total,
    }


def _error(
    status: int, code: str, message: str, headers: dict[str, str] | None = None
) -> HttpResponse:
    return HttpResponse.json(status, {"error": code, "message": message}, headers)


class MockBackend:
    """One isolated backend: its own carts, fault state and request log."""

    def __init__(
        self,
        plan: FaultPlan,
        *,
        seed: int,
        clock: Clock,
        scope: str = "default",
        on_record: Callable[[RequestRecord], None] | None = None,
    ) -> None:
        self.plan = plan
        self.seed = seed
        self.scope = scope
        self.clock = clock
        self.services = _Services()
        self.log: list[RequestRecord] = []
        self._on_record = on_record
        self._seen: dict[str, int] = defaultdict(int)
        self._consecutive: dict[tuple[int, str], int] = defaultdict(int)
        self._idempotency: dict[tuple[str, str], tuple[str, HttpResponse]] = {}
        self._lock = threading.RLock()

    # ── state the harness may read directly (never through the faulty surface) ──

    def cart_snapshot(self, cart_id: str, tenant_id: str) -> dict[str, Any]:
        with self._lock:
            cart = self.services.carts._carts.get(cart_id)
            if cart is None:
                return {"cart_id": cart_id, "tenant_id": tenant_id, "lines": [], "total": 0}
            return serialize_cart(cart)

    # ── request handling ──

    def handle(self, request: HttpRequest, *, tag: str | None = None) -> Delivery:
        with self._lock:
            return self._handle(request, tag)

    def finish(self, delivery: Delivery, *, outcome: Outcome, t_end: float) -> RequestRecord:
        """Close a request's record once the transport knows how it ended."""
        record = delivery.record.model_copy(update={"outcome": outcome, "t_end": round(t_end, 6)})
        with self._lock:
            self.log.append(record)
        if self._on_record is not None:
            self._on_record(record)
        return record

    def _handle(self, request: HttpRequest, tag: str | None) -> Delivery:
        t0 = self.clock.now()
        method = request.method.upper()
        path = unquote(request.path)
        query = {k: v for k, v in sorted(request.query.items())}
        body_hash = (
            stable_hash(request.body.decode(errors="replace"), length=8) if request.body else ""
        )
        signature = stable_hash([method, path, query, body_hash], length=12)
        occurrence = self._seen[signature]
        self._seen[signature] += 1
        matched = match_endpoint(method, path)
        endpoint = matched[0] if matched else None
        record = RequestRecord(
            seq=len(self.log),
            t_start=round(t0, 6),
            t_end=round(t0, 6),
            method=method,
            path=path,
            endpoint=endpoint.id if endpoint else None,
            signature=signature,
            occurrence=occurrence,
            tag=tag,
            tenant=request.headers.get(TENANT_HEADER),
            idempotency_key=request.headers.get(IDEMPOTENCY_HEADER),
            page_token=query.get("page_token"),
        )
        if matched is None:
            response = _error(404, "no_route", f"no endpoint for {method} {path}")
            return Delivery(record.model_copy(update={"status": 404}), response, BASE_LATENCY_S)
        endpoint, params = matched
        decision = self._decide(endpoint, signature, occurrence, t0)
        fault = decision.fault
        update: dict[str, Any] = {"fault": fault, "rule": decision.rule}

        if fault in PRE_PROCESSING:
            if fault is FaultKind.CONNECTION_RESET:
                return Delivery(record.model_copy(update=update), None, BASE_LATENCY_S, "reset")
            spec = FAULTS[fault]
            headers = {}
            if decision.retry_after is not None:
                headers["retry-after"] = str(decision.retry_after)
                update["retry_after_s"] = decision.retry_after
            assert spec.status is not None
            response = _error(spec.status, fault.value, spec.title, headers)
            update["status"] = spec.status
            return Delivery(record.model_copy(update=update), response, BASE_LATENCY_S)

        response, committed, replayed = self._process(
            endpoint,
            params,
            query,
            request,
            force_page_size=1 if fault is FaultKind.PARTIAL_PAGE else None,
        )
        update.update(committed=committed, replayed=replayed, status=response.status)
        if response.status == 200:
            update["next_page_token"] = _next_token(response)
        latency = BASE_LATENCY_S
        drop: Literal["reset", "reset_after_commit"] | None = None
        if fault in BODY_FAULTS and response.status != 200:
            # Nothing to corrupt in an error answer: the request met no fault after all.
            update.update(fault=None, rule=None)
            fault = None
        if fault is FaultKind.SCHEMA_DRIFT:
            response = _drift(endpoint.id, response)
        elif fault is FaultKind.MALFORMED_JSON:
            response = HttpResponse(
                response.status, response.headers, response.body[: max(1, len(response.body) // 2)]
            )
        elif fault is FaultKind.SLOW:
            latency = SLOW_LATENCY_S
        elif fault is FaultKind.TIMEOUT:
            latency = HANG_LATENCY_S
        elif fault is FaultKind.RESET_AFTER_COMMIT:
            drop = "reset_after_commit"
        return Delivery(record.model_copy(update=update), response, latency, drop)

    def _decide(self, endpoint: Endpoint, signature: str, occurrence: int, t: float) -> _Decision:
        for i, rule in enumerate(self.plan.rules):
            if not rule.covers(endpoint.id):
                continue
            if isinstance(rule, PersistentRule):
                if rule.fault is FaultKind.PARTIAL_PAGE and not endpoint.paged:
                    continue
                if FAULTS[rule.fault].applies == "write" and not endpoint.write:
                    continue
                return _Decision(rule.fault, i, rule.retry_after_s)
            if isinstance(rule, WindowRule):
                if rule.active(t):
                    return _Decision(
                        rule.fault, i, rule.retry_after_s(t) if rule.retry_after else None
                    )
                continue
            assert isinstance(rule, TransientRule)
            key = (i, signature)
            if self._consecutive[key] >= rule.max_consecutive:
                self._consecutive[key] = 0
                continue
            if choose(self.seed, self.scope, "fire", i, signature, occurrence) >= rule.rate:
                self._consecutive[key] = 0
                continue
            mix = {
                k: w for k, w in rule.mix.items() if FAULTS[k].applies != "write" or endpoint.write
            }
            if not mix:
                continue
            self._consecutive[key] += 1
            kind = pick(mix, choose(self.seed, self.scope, "kind", i, signature, occurrence))
            return _Decision(kind, i)
        return _Decision()

    # ── the routes: thin HTTP wrappers over the repository's stubs ──

    def _process(
        self,
        endpoint: Endpoint,
        params: dict[str, str],
        query: dict[str, str],
        request: HttpRequest,
        *,
        force_page_size: int | None,
    ) -> tuple[HttpResponse, bool, bool]:
        tenant = request.headers.get(TENANT_HEADER)
        if not tenant:
            return (
                _error(400, "missing_tenant", f"the {TENANT_HEADER} header is required"),
                False,
                False,
            )
        s = self.services
        try:
            if endpoint.id == "catalog.search":
                if "q" not in query:
                    return _error(400, "bad_request", "q is required"), False, False
                hits = s.catalog.search(
                    tenant,
                    query["q"],
                    query.get("formulary_id") or None,
                    query.get("formulary_only", "false").lower() == "true",
                )
                size = force_page_size or min(
                    int(query.get("page_size", DEFAULT_PAGE_SIZE)), MAX_PAGE_SIZE
                )
                token = query.get("page_token")
                nxt: str | None
                offset = _parse_token(token)
                if force_page_size is not None and not token:
                    # Short pages start with an *empty* first page that still carries a
                    # continuation token, as filtered scans do: only a client that follows
                    # next_page_token ever sees a result.
                    page, nxt = [], f"o{offset}"
                else:
                    page = hits[offset : offset + size]
                    nxt = f"o{offset + size}" if offset + size < len(hits) else None
                return (
                    HttpResponse.json(
                        200, {"products": [asdict(p) for p in page], "next_page_token": nxt}
                    ),
                    False,
                    False,
                )
            if endpoint.id == "catalog.product":
                product = s.catalog.get(tenant, params["sku"])
                if product is None:
                    return (
                        _error(404, "not_found", f"sku {params['sku']!r} not found"),
                        False,
                        False,
                    )
                return HttpResponse.json(200, asdict(product)), False, False
            if endpoint.id == "suppliers.offers":
                offers = s.suppliers.offers_for(tenant, query["sku"], int(query["qty"]))
                return HttpResponse.json(200, {"offers": [asdict(o) for o in offers]}), False, False
            if endpoint.id == "carts.open":
                return (
                    HttpResponse.json(200, serialize_cart(s.carts.open(tenant, params["cart_id"]))),
                    False,
                    False,
                )
            if endpoint.id == "carts.lines":
                return self._add_line(tenant, params["cart_id"], request)
            if endpoint.id == "drugs.lookup":
                drug = s.drugs.lookup(params["sku_or_ndc"])
                if drug is None:
                    return (
                        _error(404, "not_found", f"no drug record for {params['sku_or_ndc']!r}"),
                        False,
                        False,
                    )
                return HttpResponse.json(200, asdict(drug)), False, False
            if endpoint.id == "licenses.list":
                ids = tuple(i for i in query.get("ids", "").split(",") if i)
                records = s.licenses.get_many(ids)
                return (
                    HttpResponse.json(200, {"licenses": [asdict(r) for r in records]}),
                    False,
                    False,
                )
            if endpoint.id == "inventory.expiry":
                days = s.inventory.days_to_expiry(params["sku"], query.get("lot_id") or None)
                return (
                    HttpResponse.json(
                        200,
                        {
                            "sku": params["sku"],
                            "lot_id": query.get("lot_id"),
                            "days_to_expiry": days,
                        },
                    ),
                    False,
                    False,
                )
        except (KeyError, ValueError) as exc:
            return _error(400, "bad_request", f"invalid request: {exc}"), False, False
        raise AssertionError(endpoint.id)

    def _add_line(
        self, tenant: str, cart_id: str, request: HttpRequest
    ) -> tuple[HttpResponse, bool, bool]:
        key = request.headers.get(IDEMPOTENCY_HEADER)
        body_text = request.body.decode(errors="replace")
        if key is not None and (cart_id, key) in self._idempotency:
            stored_body, stored = self._idempotency[(cart_id, key)]
            if stored_body != canonical_json(_loads(body_text)):
                return (
                    _error(422, "idempotency_mismatch", "key reused with a different body"),
                    False,
                    False,
                )
            return stored, False, True
        try:
            body = json.loads(body_text)
            line = {k: body[k] for k in ("sku", "qty", "supplier_id", "unit_price")}
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            return _error(400, "bad_request", f"invalid cart line: {exc}"), False, False
        if cart_id not in self.services.carts._carts:
            return _error(404, "not_found", f"cart {cart_id!r} not found"), False, False
        cart = self.services.carts.add_line(cart_id, **line)
        response = HttpResponse.json(200, serialize_cart(cart))
        if key is not None:
            self._idempotency[(cart_id, key)] = (canonical_json(body), response)
        return response, True, False


def _loads(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def _parse_token(token: str | None) -> int:
    if not token:
        return 0
    if not token.startswith("o") or not token[1:].isdigit():
        raise ValueError(f"bad page_token {token!r}")
    return int(token[1:])


def _next_token(response: HttpResponse) -> str | None:
    try:
        payload = json.loads(response.body)
    except json.JSONDecodeError:
        return None
    token = payload.get("next_page_token") if isinstance(payload, dict) else None
    return str(token) if token else None


def _drift(endpoint_id: str, response: HttpResponse) -> HttpResponse:
    old, new = DRIFT[endpoint_id]
    payload = json.loads(response.body)

    def rename(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {(new if k == old else k): rename(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [rename(v) for v in obj]
        return obj

    return HttpResponse(response.status, response.headers, json.dumps(rename(payload)).encode())
