"""Side-effect isolation: shadow runs never touch production state.

The procurement assistant writes to the buyer's cart (``add_to_cart``). In a
shadow deployment the candidate must see exactly the state production saw —
the cart *before* production handled the request — but every write it makes
must land somewhere production never reads.

* :class:`ProdState` is the production cart store (the agent's own
  ``CartService``), shared by every production request, behind a write
  journal (:class:`JournaledCarts`).
* :func:`fork_cart` snapshots one cart *before* production runs; the shadow
  arm gets a :class:`SandboxCarts` service seeded with that snapshot, so its
  reads match production's and its writes stay in the sandbox.
* :class:`IsolationAudit` reads the journal. Every write records which arm's
  execution context made it (:data:`EXECUTION_ARM`, set by the executor and
  inherited by worker threads), so a production-store write made while a
  shadow arm was executing is a violation — attributed to its request even
  when production requests run concurrently, as they do behind the live
  proxy. Batch experiments, which run one request at a time, also check that
  the journal did not move at all across each shadow run.

The audit is independent of the sandbox: a misconfigured deployment (a shadow
wired to production backends) is caught, not assumed away. The self-test
plants exactly that bug.
"""

from __future__ import annotations

import threading
from contextvars import ContextVar
from typing import Any

from pydantic import BaseModel, ConfigDict

from evalkit.hashing import stable_hash
from evalkit.sut.repo_agents._loader import import_agent_module
from evalkit.sut.repo_agents.procurement_assistant import ProcurementBackends
from shadow_eval.traffic import CartLineRecord

EXECUTION_ARM: ContextVar[str | None] = ContextVar("shadow_eval_arm", default=None)
EXECUTION_REQUEST: ContextVar[str | None] = ContextVar("shadow_eval_request", default=None)


def _stubs() -> Any:
    return import_agent_module("agents.procurement_assistant.stubs")


def cart_lines(cart: Any) -> list[CartLineRecord]:
    return [
        CartLineRecord(
            sku=line.sku, qty=line.qty, supplier_id=line.supplier_id, unit_price=line.unit_price
        )
        for line in cart.lines
    ]


class JournaledCarts:
    """Production's ``CartService`` behind a write journal.

    Every state change (a cart created on first open, a line added) bumps
    :attr:`version` and, when it happens inside a shadow arm's execution
    context, is recorded in :attr:`shadow_writes` with its request id.
    """

    def __init__(self) -> None:
        self._service = _stubs().CartService()
        self._lock = threading.Lock()
        self.version = 0
        self.shadow_writes: dict[str, int] = {}
        """request id -> production writes made inside that request's shadow run."""

    def _note_write(self) -> None:
        with self._lock:
            self.version += 1
            if EXECUTION_ARM.get() == "shadow":
                rid = EXECUTION_REQUEST.get() or "?"
                self.shadow_writes[rid] = self.shadow_writes.get(rid, 0) + 1

    def take_shadow_writes(self, request_id: str) -> int:
        with self._lock:
            return self.shadow_writes.pop(request_id, 0)

    def get(self, cart_id: str) -> Any:
        return self._service._carts.get(cart_id)

    def items(self) -> list[tuple[str, Any]]:
        with self._lock:
            return sorted(self._service._carts.items())

    def __len__(self) -> int:
        return len(self._service._carts)

    def open(self, tenant_id: str, cart_id: str) -> Any:
        if cart_id not in self._service._carts:
            self._note_write()
        return self._service.open(tenant_id, cart_id)

    def add_line(
        self, cart_id: str, sku: str, qty: int, supplier_id: str, unit_price: float
    ) -> Any:
        self._note_write()
        return self._service.add_line(cart_id, sku, qty, supplier_id, unit_price)


class ProdState:
    """The production cart store plus read-only catalogue and supplier services."""

    def __init__(self) -> None:
        stubs = _stubs()
        self.carts = JournaledCarts()
        self.catalog = stubs.CatalogService()
        self.suppliers = stubs.SupplierService()

    def lines(self, cart_id: str) -> list[CartLineRecord]:
        cart = self.carts.get(cart_id)
        return [] if cart is None else cart_lines(cart)

    @property
    def version(self) -> int:
        return self.carts.version

    def fingerprint(self) -> str:
        """Content hash of every production cart (end-of-run comparison)."""
        return stable_hash(
            {
                cid: [line.model_dump() for line in cart_lines(cart)]
                for cid, cart in self.carts.items()
            }
        )

    @property
    def cart_count(self) -> int:
        return len(self.carts)

    def backends(self, tenant: Any, cart_id: str) -> ProcurementBackends:
        return ProcurementBackends(catalog=self.catalog, suppliers=self.suppliers, carts=self.carts)


class SandboxCarts:
    """A cart service holding one forked cart. Writes never leave this object."""

    def __init__(self, tenant_id: str, cart_id: str, lines: list[CartLineRecord]) -> None:
        stubs = _stubs()
        self._service = stubs.CartService()
        cart = stubs.Cart(cart_id=cart_id, tenant_id=tenant_id)
        for line in lines:
            cart.lines.append(
                stubs.CartLine(
                    sku=line.sku,
                    qty=line.qty,
                    supplier_id=line.supplier_id,
                    unit_price=line.unit_price,
                )
            )
        self._service._carts[cart_id] = cart

    def open(self, tenant_id: str, cart_id: str) -> Any:
        return self._service.open(tenant_id, cart_id)

    def add_line(
        self, cart_id: str, sku: str, qty: int, supplier_id: str, unit_price: float
    ) -> Any:
        return self._service.add_line(cart_id, sku, qty, supplier_id, unit_price)


def fork_cart(prod: ProdState, cart_id: str) -> list[CartLineRecord]:
    """Snapshot one production cart; take it *before* production handles the request."""
    return prod.lines(cart_id)


def sandbox_backends(
    prod_catalog: Any,
    prod_suppliers: Any,
    tenant_id: str,
    cart_id: str,
    snapshot: list[CartLineRecord],
) -> ProcurementBackends:
    """Backends for a shadow run: production's read-only services, a sandboxed cart."""
    return ProcurementBackends(
        catalog=prod_catalog,
        suppliers=prod_suppliers,
        carts=SandboxCarts(tenant_id, cart_id, snapshot),
    )


class IsolationViolation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    request_id: str
    writes: int
    """Production writes attributed to this request's shadow run."""


class IsolationReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    shadow_runs_audited: int
    violation_count: int
    violations: list[IsolationViolation]
    """The first 50 violations."""
    prod_carts: int
    prod_fingerprint: str

    @property
    def clean(self) -> bool:
        return self.violation_count == 0


class IsolationAudit:
    """Reads production's write journal for writes made by shadow runs."""

    def __init__(self, prod: ProdState) -> None:
        self._prod = prod
        self.audited = 0
        self.violations: list[IsolationViolation] = []

    def before(self) -> int:
        return self._prod.version

    def after(self, request_id: str, before: int | None = None) -> bool:
        """Record one audited shadow run; ``True`` when production state was not touched.

        ``before`` (the journal version when the shadow run started) is only
        meaningful when nothing else writes concurrently, i.e. in batch runs.
        """
        self.audited += 1
        writes = self._prod.carts.take_shadow_writes(request_id)
        if before is not None:
            writes = max(writes, self._prod.version - before)
        if writes:
            self.violations.append(IsolationViolation(request_id=request_id, writes=writes))
            return False
        return True

    def report(self) -> IsolationReport:
        return IsolationReport(
            shadow_runs_audited=self.audited,
            violation_count=len(self.violations),
            violations=list(self.violations[:50]),
            prod_carts=self._prod.cart_count,
            prod_fingerprint=self._prod.fingerprint(),
        )
