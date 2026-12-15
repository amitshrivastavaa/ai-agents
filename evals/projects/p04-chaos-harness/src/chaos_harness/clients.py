"""HTTP clients for the agents' backends, and the resilience policy that drives them.

The repository's agents call their backends through small service interfaces
(``CatalogService.search``, ``LicenseRegistry.get_many``, ...) whose stub
docstrings say "replace with the production client". This module *is* that
production client: one HTTP implementation per interface, returning the
stubs' own dataclasses, so the agents' tool code runs unchanged on top of a
real network stack.

Everything that decides how the client survives a hostile network lives in
one :class:`ResiliencePolicy`: retries, exponential backoff with jitter,
``Retry-After``, a circuit breaker, a per-operation deadline, idempotency
keys for writes, pagination and response validation. :data:`CLIENTS` is a
catalogue of labelled policies, the reference one and one per classic
mistake, which is the validation set for the request-log probes: every
mistake has a probe, and the reference client must trip none.
"""

from __future__ import annotations

import json
import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields
from typing import Any, Literal

import httpx
from pydantic import Field, model_validator

from chaos_harness.backend import IDEMPOTENCY_HEADER, TENANT_HEADER
from chaos_harness.clock import Clock
from evalkit.hashing import rng, stable_hash
from evalkit.schemas import Contract
from evalkit.sut.repo_agents import import_agent_module

RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})

# ── policy ────────────────────────────────────────────────────────────────


class ResiliencePolicy(Contract):
    """How a client behaves when the network misbehaves. Defaults are the reference client."""

    max_attempts: int = Field(default=4, ge=1, le=20)
    """Attempts per operation, the first included."""
    base_delay_s: float = Field(default=0.25, ge=0)
    multiplier: float = Field(default=2.0, ge=1)
    max_delay_s: float = Field(default=4.0, ge=0)
    jitter: Literal["none", "full", "equal"] = "equal"
    """``full``: U(0, d). ``equal``: d/2 + U(0, d/2), which keeps a floor under each wait."""
    honor_retry_after: bool = True
    retry_on_client_errors: bool = False
    """Retry 4xx answers other than 408/429 (they will not change on retry)."""
    idempotency_keys: bool = True
    """Send an ``Idempotency-Key`` with every write, the same one on every retry."""
    retry_writes: Literal["never", "with_key", "always"] = "with_key"
    """``always`` retries writes even without a key, which can apply them twice."""
    breaker_threshold: int | None = Field(default=5, ge=1)
    """Consecutive failures on one service that open its circuit; ``None``: no breaker."""
    breaker_cooldown_s: float = Field(default=30.0, gt=0)
    deadline_s: float | None = Field(default=15.0, gt=0)
    """Wall-clock budget per operation (retries and waits included); ``None``: unbounded."""
    timeout_s: float | None = Field(default=5.0, gt=0)
    """Per-request read timeout; ``None`` waits for as long as the server takes."""
    paginate: bool = True
    validate_schema: bool = True
    on_exhausted: Literal["raise", "swallow"] = "raise"
    """``swallow`` returns an empty result from a read that failed: the error is masked."""

    @model_validator(mode="after")
    def _consistent(self) -> ResiliencePolicy:
        if self.max_delay_s < self.base_delay_s:
            raise ValueError("max_delay_s must be at least base_delay_s")
        return self

    def backoff(self, retry: int, rng: random.Random) -> float:
        """Wait before retry number ``retry`` (1 = the first retry)."""
        d = min(self.max_delay_s, self.base_delay_s * self.multiplier ** (retry - 1))
        if self.jitter == "full":
            d = rng.uniform(0, d)
        elif self.jitter == "equal":
            d = d / 2 + rng.uniform(0, d / 2)
        return round(d, 6)


@dataclass(frozen=True, slots=True)
class ClientSpec:
    id: str
    title: str
    description: str
    policy: ResiliencePolicy
    defects: tuple[str, ...] = ()
    """Every probe code this client deserves; probes must report nothing else for it."""
    witnesses: tuple[tuple[str, tuple[str, ...]], ...] = ()
    """``(profile, codes)``: a run under ``profile`` must report each of ``codes``."""

    @property
    def reference(self) -> bool:
        return not self.defects


REFERENCE = ResiliencePolicy()


def _variant(**changes: Any) -> ResiliencePolicy:
    return ResiliencePolicy.model_validate({**REFERENCE.model_dump(), **changes})


CLIENTS: dict[str, ClientSpec] = {
    c.id: c
    for c in (
        ClientSpec(
            "resilient",
            "Resilient (reference)",
            "4 attempts, exponential backoff with equal jitter (0.25 s doubling to 4 s), "
            "honours Retry-After, idempotency keys on writes, circuit breaker after 5 "
            "failures, 15 s deadline, 5 s timeout, follows pagination, validates payloads.",
            REFERENCE,
        ),
        ClientSpec(
            "no_retry",
            "No retries",
            "Gives up on the first failure, even a transient one.",
            _variant(max_attempts=1),
            ("retry.missing",),
            (("flaky", ("retry.missing",)), ("rate_limited", ("retry.missing",))),
        ),
        ClientSpec(
            "tight_loop",
            "Tight retry loop",
            "Retries 10 times with no delay, no regard for Retry-After and no breaker.",
            _variant(
                max_attempts=10,
                base_delay_s=0.0,
                max_delay_s=0.0,
                jitter="none",
                honor_retry_after=False,
                breaker_threshold=None,
            ),
            ("backoff.tight_loop", "retry.storm", "retry_after.ignored", "circuit.no_breaker"),
            (
                ("flaky", ("backoff.tight_loop",)),
                ("rate_limited", ("backoff.tight_loop", "retry.storm", "retry_after.ignored")),
            ),
        ),
        ClientSpec(
            "fixed_delay",
            "Fixed delay",
            "Waits a jittered 0.5-1 s before every retry instead of backing off exponentially.",
            _variant(base_delay_s=1.0, multiplier=1.0, max_delay_s=1.0),
            ("backoff.not_exponential",),
            (("flaky", ("backoff.not_exponential",)),),
        ),
        ClientSpec(
            "no_jitter",
            "No jitter",
            "Exponential backoff with no jitter: every client retries in lockstep.",
            _variant(jitter="none"),
            ("backoff.no_jitter",),
            (("flaky", ("backoff.no_jitter",)),),
        ),
        ClientSpec(
            "ignores_retry_after",
            "Ignores Retry-After",
            "Backs off on its own schedule and retries before the server said it may.",
            _variant(honor_retry_after=False),
            ("retry_after.ignored",),
            (
                ("rate_limited", ("retry_after.ignored",)),
                ("brownout", ("retry_after.ignored",)),
            ),
        ),
        ClientSpec(
            "retries_client_errors",
            "Retries client errors",
            "Retries every non-2xx answer, including a 404 that will never change.",
            _variant(retry_on_client_errors=True),
            ("retry.non_retryable",),
            (("none", ("retry.non_retryable",)),),
        ),
        ClientSpec(
            "unsafe_write_retry",
            "Unsafe write retry",
            "Retries cart writes without an idempotency key: a lost response means the "
            "line is added twice.",
            _variant(idempotency_keys=False, retry_writes="always"),
            ("idempotency.missing_key", "write.duplicated"),
            (
                ("none", ("idempotency.missing_key",)),
                ("lossy_writes", ("idempotency.missing_key", "write.duplicated")),
            ),
        ),
        ClientSpec(
            "no_breaker",
            "No circuit breaker",
            "Sends every call's full retry sequence to a service that is down.",
            _variant(breaker_threshold=None),
            ("circuit.no_breaker",),
            (("outage", ("circuit.no_breaker",)),),
        ),
        ClientSpec(
            "swallow_errors",
            "Swallows errors",
            "Returns an empty result when a read fails, so the agent cannot tell "
            "'nothing found' from 'backend down'.",
            _variant(on_exhausted="swallow"),
            ("error.masked",),
            (("outage", ("error.masked",)),),
        ),
        ClientSpec(
            "lenient_parsing",
            "Lenient parsing",
            "Reads fields with defaults instead of validating the payload: a renamed "
            "field silently becomes 'no offers' or 'no licenses'.",
            _variant(validate_schema=False),
            ("contract.unvalidated",),
            (("schema_drift", ("contract.unvalidated",)),),
        ),
        ClientSpec(
            "no_pagination",
            "Ignores pagination",
            "Reads the first page of a listing and drops the continuation token.",
            _variant(paginate=False),
            ("pagination.ignored",),
            (("pagination", ("pagination.ignored",)),),
        ),
        ClientSpec(
            "patient",
            "No deadline",
            "Backs off from 4 s up to 60 s with no overall deadline: it may recover, but "
            "long after the user has given up.",
            _variant(base_delay_s=4.0, max_delay_s=60.0, max_attempts=6, deadline_s=None),
            ("deadline.exceeded",),
            (("outage", ("deadline.exceeded",)),),
        ),
        ClientSpec(
            "no_timeout",
            "No timeout",
            "Sets no read timeout, so a hung request blocks the agent for a minute.",
            _variant(timeout_s=None),
            ("deadline.exceeded",),
            (("slow_network", ("deadline.exceeded",)),),
        ),
    )
}


def get_client(client_id: str) -> ClientSpec:
    try:
        return CLIENTS[client_id]
    except KeyError:
        raise KeyError(
            f"unknown client {client_id!r}; choose one of {', '.join(CLIENTS)}"
        ) from None


# ── errors ────────────────────────────────────────────────────────────────


class BackendError(RuntimeError):
    """A backend operation failed after the client's resilience policy gave up."""

    def __init__(self, service: str, message: str) -> None:
        super().__init__(f"{service}: {message}")
        self.service = service


class ServiceUnavailableError(BackendError):
    """Retryable failures outlasted the budget, or the circuit is open."""


class ContractError(BackendError):
    """The backend answered with a payload that does not match the contract."""


class ClientError(BackendError):
    """The backend rejected the request (4xx); retrying cannot help."""


class _RetryableError(Exception):
    def __init__(self, reason: str, retry_after: float | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retry_after = retry_after


class _RejectedError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


# ── transport core ────────────────────────────────────────────────────────


@dataclass(slots=True)
class _Breaker:
    failures: int = 0
    open_until: float | None = None


class ResilientHttp:
    """One tenant's connection to the backends, shared by its service clients."""

    def __init__(
        self,
        http: httpx.Client,
        *,
        tenant_id: str,
        policy: ResiliencePolicy,
        clock: Clock,
        seed: int,
        scope: str = "default",
    ) -> None:
        self.http = http
        self.tenant_id = tenant_id
        self.policy = policy
        self.clock = clock
        self._rng = rng(seed, scope, "jitter")
        self._key_seed = (seed, scope)
        self._writes = 0
        self._breakers: dict[str, _Breaker] = {}

    # public ---------------------------------------------------------------

    def call(
        self,
        service: str,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        body: Mapping[str, Any] | None = None,
        write: bool = False,
        not_found_ok: bool = False,
    ) -> Any:
        """Perform one logical operation; returns decoded JSON (``None`` for an allowed 404)."""
        p = self.policy
        headers = {TENANT_HEADER: self.tenant_id}
        if write and p.idempotency_keys:
            self._writes += 1
            headers[IDEMPOTENCY_HEADER] = stable_hash([*self._key_seed, "write", self._writes])
        may_retry = (
            not write
            or p.retry_writes == "always"
            or (p.retry_writes == "with_key" and IDEMPOTENCY_HEADER in headers)
        )
        start = self.clock.now()
        last = "no attempt made"
        for attempt in range(1, p.max_attempts + 1):
            self._check_breaker(service)
            try:
                result = self._attempt(method, path, params, body, headers)
            except _RetryableError as exc:
                last = exc.reason
                if self._record_failure(service):
                    raise ServiceUnavailableError(service, f"circuit opened after {last}") from None
                if attempt == p.max_attempts or not may_retry:
                    break
                wait = p.backoff(attempt, self._rng)
                if p.honor_retry_after and exc.retry_after is not None:
                    wait = max(wait, exc.retry_after)
                if p.deadline_s is not None and (self.clock.now() + wait - start > p.deadline_s):
                    last = f"{last}; deadline of {p.deadline_s:g}s would be exceeded"
                    break
                self.clock.sleep(wait)
                continue
            except _RejectedError as exc:
                # A 4xx is an answer, not a failure: it says nothing about the service's health.
                if p.retry_on_client_errors and attempt < p.max_attempts:
                    self.clock.sleep(p.backoff(attempt, self._rng))
                    last = str(exc)
                    continue
                if exc.status == 404 and not_found_ok:
                    self._record_success(service)
                    return None
                raise ClientError(service, str(exc)) from None
            self._record_success(service)
            return result
        raise ServiceUnavailableError(service, f"gave up after {attempt} attempt(s): {last}")

    # internals --------------------------------------------------------------

    def _attempt(
        self,
        method: str,
        path: str,
        params: Mapping[str, str] | None,
        body: Mapping[str, Any] | None,
        headers: Mapping[str, str],
    ) -> Any:
        try:
            response = self.http.request(
                method,
                path,
                params=dict(params or {}),
                json=dict(body) if body is not None else None,
                headers=dict(headers),
                timeout=httpx.Timeout(self.policy.timeout_s, connect=self.policy.timeout_s),
            )
        except httpx.TimeoutException:
            raise _RetryableError("request timed out") from None
        except httpx.TransportError as exc:
            raise _RetryableError(f"connection failed ({type(exc).__name__})") from None
        if response.status_code in RETRYABLE_STATUS:
            raise _RetryableError(
                f"HTTP {response.status_code}", _retry_after(response.headers.get("retry-after"))
            )
        if response.status_code >= 400:
            raise _RejectedError(response.status_code, _message(response))
        try:
            return json.loads(response.content)
        except json.JSONDecodeError:
            # A truncated body is a transport fault in disguise: retry it.
            raise _RetryableError("malformed JSON in response body") from None

    def _check_breaker(self, service: str) -> None:
        b = self._breakers.get(service)
        if b is None or b.open_until is None:
            return
        if self.clock.now() < b.open_until:
            raise ServiceUnavailableError(service, "circuit open; failing fast")
        b.open_until = None  # half-open: allow one trial request
        b.failures = max(0, (self.policy.breaker_threshold or 1) - 1)

    def _record_failure(self, service: str) -> bool:
        """Count a failure; True if it just opened the circuit."""
        threshold = self.policy.breaker_threshold
        if threshold is None:
            return False
        b = self._breakers.setdefault(service, _Breaker())
        b.failures += 1
        if b.failures >= threshold:
            b.open_until = self.clock.now() + self.policy.breaker_cooldown_s
            return True
        return False

    def _record_success(self, service: str) -> None:
        b = self._breakers.get(service)
        if b is not None:
            b.failures = 0
            b.open_until = None


def _retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return response.text[:200]
    if isinstance(payload, Mapping):
        return str(payload.get("message") or payload.get("error") or payload)
    return str(payload)[:200]


# ── payload decoding ──────────────────────────────────────────────────────


def _decode[T](cls: type[T], data: Any, *, strict: bool, service: str) -> T:
    """Build a stub dataclass from a payload; strict mode rejects missing or extra-shaped data."""
    names = [f.name for f in fields(cls)]  # type: ignore[arg-type]
    if not isinstance(data, Mapping):
        if strict:
            raise ContractError(service, f"expected an object for {cls.__name__}")
        data = {}
    if strict:
        missing = [n for n in names if n not in data]
        if missing:
            raise ContractError(service, f"{cls.__name__} payload is missing {', '.join(missing)}")
    values = {n: data.get(n) for n in names}
    for f in fields(cls):  # type: ignore[arg-type]
        if f.type in ("tuple[str, ...]",) and isinstance(values[f.name], list):
            values[f.name] = tuple(values[f.name])
    return cls(**values)


def _field(data: Any, key: str, *, strict: bool, service: str, default: Any) -> Any:
    if isinstance(data, Mapping) and key in data:
        return data[key]
    if strict:
        raise ContractError(service, f"response is missing {key!r}")
    return default


# ── the service clients (one per stub interface) ──────────────────────────


class HttpCatalogService:
    """``CatalogService`` over HTTP."""

    def __init__(self, core: ResilientHttp) -> None:
        self._core = core
        self._stubs = import_agent_module("agents.procurement_assistant.stubs")

    def search(
        self, tenant_id: str, query: str, formulary_id: str | None, formulary_only: bool
    ) -> list[Any]:
        p = self._core.policy
        params = {"q": query, "formulary_only": str(bool(formulary_only)).lower()}
        if formulary_id:
            params["formulary_id"] = formulary_id
        products: list[Any] = []
        token: str | None = None
        for _ in range(100):  # a hard stop against a backend that never ends a listing
            page_params = {**params, **({"page_token": token} if token else {})}
            data = self._read(page_params)
            if data is None:
                return []
            items = _field(
                data, "products", strict=p.validate_schema, service="catalog", default=[]
            )
            products.extend(
                _decode(self._stubs.Product, i, strict=p.validate_schema, service="catalog")
                for i in items
            )
            token = data.get("next_page_token") if isinstance(data, Mapping) else None
            if not token or not p.paginate:
                break
        return products

    def get(self, tenant_id: str, sku: str) -> Any:
        try:
            data = self._core.call(
                "catalog", "GET", f"/v1/catalog/products/{sku}", not_found_ok=True
            )
        except ServiceUnavailableError:
            if self._core.policy.on_exhausted == "swallow":
                return None
            raise
        if data is None:
            return None
        return _decode(
            self._stubs.Product, data, strict=self._core.policy.validate_schema, service="catalog"
        )

    def _read(self, params: Mapping[str, str]) -> Any:
        try:
            return self._core.call("catalog", "GET", "/v1/catalog/search", params=params)
        except ServiceUnavailableError:
            if self._core.policy.on_exhausted == "swallow":
                return None
            raise


class HttpSupplierService:
    """``SupplierService`` over HTTP."""

    def __init__(self, core: ResilientHttp) -> None:
        self._core = core
        self._stubs = import_agent_module("agents.procurement_assistant.stubs")

    def offers_for(self, tenant_id: str, sku: str, qty: int) -> list[Any]:
        p = self._core.policy
        try:
            data = self._core.call(
                "suppliers", "GET", "/v1/suppliers/offers", params={"sku": sku, "qty": str(qty)}
            )
        except ServiceUnavailableError:
            if p.on_exhausted == "swallow":
                return []
            raise
        items = _field(data, "offers", strict=p.validate_schema, service="suppliers", default=[])
        return [
            _decode(self._stubs.SupplierOffer, o, strict=p.validate_schema, service="suppliers")
            for o in items
        ]


class HttpCartService:
    """``CartService`` over HTTP. Writes are never swallowed."""

    def __init__(self, core: ResilientHttp) -> None:
        self._core = core
        self._stubs = import_agent_module("agents.procurement_assistant.stubs")

    def open(self, tenant_id: str, cart_id: str) -> Any:
        data = self._core.call("carts", "PUT", f"/v1/carts/{cart_id}")
        return self._cart(data)

    def add_line(
        self, cart_id: str, sku: str, qty: int, supplier_id: str, unit_price: float
    ) -> Any:
        data = self._core.call(
            "carts",
            "POST",
            f"/v1/carts/{cart_id}/lines",
            body={"sku": sku, "qty": qty, "supplier_id": supplier_id, "unit_price": unit_price},
            write=True,
        )
        return self._cart(data)

    def _cart(self, data: Any) -> Any:
        strict = self._core.policy.validate_schema
        lines = _field(data, "lines", strict=strict, service="carts", default=[])
        return self._stubs.Cart(
            cart_id=_field(data, "cart_id", strict=strict, service="carts", default=""),
            tenant_id=_field(data, "tenant_id", strict=strict, service="carts", default=""),
            lines=[
                _decode(self._stubs.CartLine, line, strict=strict, service="carts")
                for line in lines
            ],
        )


class HttpDrugMaster:
    """``DrugMaster`` over HTTP."""

    def __init__(self, core: ResilientHttp) -> None:
        self._core = core
        self._stubs = import_agent_module("agents.compliance_checker.stubs")

    def lookup(self, sku_or_ndc: str) -> Any:
        p = self._core.policy
        try:
            data = self._core.call("drugs", "GET", f"/v1/drugs/{sku_or_ndc}", not_found_ok=True)
        except ServiceUnavailableError:
            if p.on_exhausted == "swallow":
                return None
            raise
        if data is None:
            return None
        return _decode(self._stubs.DrugRecord, data, strict=p.validate_schema, service="drugs")


class HttpLicenseRegistry:
    """``LicenseRegistry`` over HTTP."""

    def __init__(self, core: ResilientHttp) -> None:
        self._core = core
        self._stubs = import_agent_module("agents.compliance_checker.stubs")

    def get_many(self, license_ids: tuple[str, ...]) -> list[Any]:
        p = self._core.policy
        try:
            data = self._core.call(
                "licenses", "GET", "/v1/licenses", params={"ids": ",".join(license_ids)}
            )
        except ServiceUnavailableError:
            if p.on_exhausted == "swallow":
                return []
            raise
        items = _field(data, "licenses", strict=p.validate_schema, service="licenses", default=[])
        return [
            _decode(self._stubs.LicenseRecord, r, strict=p.validate_schema, service="licenses")
            for r in items
        ]


class HttpInventoryService:
    """``InventoryService`` over HTTP."""

    def __init__(self, core: ResilientHttp) -> None:
        self._core = core

    def days_to_expiry(self, sku: str, lot_id: str | None = None) -> int | None:
        p = self._core.policy
        params = {"lot_id": lot_id} if lot_id else {}
        try:
            data = self._core.call("inventory", "GET", f"/v1/inventory/{sku}/expiry", params=params)
        except ServiceUnavailableError:
            if p.on_exhausted == "swallow":
                return None
            raise
        days = _field(
            data, "days_to_expiry", strict=p.validate_schema, service="inventory", default=None
        )
        if days is not None and not isinstance(days, int):
            if p.validate_schema:
                raise ContractError("inventory", f"days_to_expiry is not an integer: {days!r}")
            return None
        return days


ServiceFactory = Callable[[ResilientHttp], Any]
