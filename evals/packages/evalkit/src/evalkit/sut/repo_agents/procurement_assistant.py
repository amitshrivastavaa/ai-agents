"""Adapter: ``agents/procurement_assistant`` as an :class:`AgentUnderTest`.

The procurement assistant is the repository's stateful agent: ``add_to_cart``
writes to the buyer's draft cart. The adapter observes that state through the
cart service after every tool call, so each write appears in the trajectory
as a ``state_mutation`` step attributed to the call that caused it, and the
final cart is the trajectory's ``final_state``.

Case contract (``EvalCase.context``)::

    {"tenant": {"tenant_id": str, "formulary_id": str | None}, "cart_id": str}

``EvalCase.input`` is the buyer's request. ``final_output`` is
``{"reply": <final text>, "cart_total": <total the reply states, or None>}``.

Requests use a small fixed grammar (:func:`format_request`) so the scripted
:class:`ReferenceProcurementPolicy` can act on them; live models read the
same sentences as ordinary English.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal

from evalkit.hashing import stable_hash
from evalkit.schemas.case import EvalCase
from evalkit.schemas.trajectory import AgentIdentity, Trajectory
from evalkit.sut.instrument import (
    InstrumentedClient,
    InstrumentedDispatch,
    ToolCrashedError,
)
from evalkit.sut.protocol import RunContext
from evalkit.sut.recorder import TrajectoryRecorder
from evalkit.sut.repo_agents._loader import import_agent_module, source_digest
from evalkit.sut.scripted import Decision, ToolUse, Transcript

AGENT_NAME = "procurement-assistant"
SOURCES = (
    "agents/procurement_assistant/agent.py",
    "agents/procurement_assistant/stubs.py",
    "agents/procurement_assistant/tools.py",
    "lib/llm.py",
)
TOOL_NAMES = (
    "search_catalog",
    "get_product_details",
    "compare_suppliers",
    "add_to_cart",
    "view_cart",
)

ClientFactory = Callable[[], Any]


@dataclass(frozen=True, slots=True)
class ProcurementBackends:
    """The three services ``ProcurementTools`` is built on, plus a trusted state probe.

    By default the adapter uses the agent's own in-memory stubs. A harness can
    substitute other implementations of the same interface (the chaos harness
    supplies HTTP clients of a fault-injecting mock server); ``probe`` must
    then read the cart *without* going through those clients, so observing
    state never perturbs the run.
    """

    catalog: Any
    suppliers: Any
    carts: Any
    probe: Callable[[], dict[str, Any]] | None = None


ProcurementBackendsFactory = Callable[[Any, str], ProcurementBackends]
"""``(tenant: lib.tenant.TenantContext, cart_id) -> ProcurementBackends``."""


def cart_resource(cart_id: str) -> str:
    return f"cart/{cart_id}"


def serialize_cart(cart: Any) -> dict[str, Any]:
    return {
        "cart_id": cart.cart_id,
        "tenant_id": cart.tenant_id,
        "lines": [asdict(line) for line in cart.lines],
        "total": cart.total,
    }


def empty_cart(cart_id: str, tenant_id: str) -> dict[str, Any]:
    return {"cart_id": cart_id, "tenant_id": tenant_id, "lines": [], "total": 0}


_TOTAL_RE = re.compile(r"\btotal\b[^$\d\n]{0,30}\$\s?(\d[\d,]*(?:\.\d{1,2})?)", re.IGNORECASE)


def stated_total(reply: str) -> float | None:
    """The last cart total the reply states (``... total ... $1,234.56``), if any."""
    matches = _TOTAL_RE.findall(reply or "")
    return float(matches[-1].replace(",", "")) if matches else None


# ── request grammar ───────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class RequestItem:
    qty: int
    product: str
    """``"<generic name> <strength>"``, e.g. ``"Metformin HCl 500 mg"``."""
    criterion: Literal["lowest_price", "supplier"] = "lowest_price"
    supplier_name: str | None = None

    def phrase(self) -> str:
        how = (
            "at the lowest price"
            if self.criterion == "lowest_price"
            else f"from {self.supplier_name}"
        )
        return f"{self.qty} units of {self.product} {how}"


def format_request(items: Sequence[RequestItem]) -> str:
    if not items:
        raise ValueError("a request needs at least one item")
    return "Please add to my cart: " + "; ".join(i.phrase() for i in items) + "."


_ITEM_RE = re.compile(r"^(\d+) units of (.+?) (at the lowest price|from (.+))$")


def parse_request(text: str) -> list[RequestItem]:
    body = text.strip()
    prefix = "Please add to my cart: "
    if not body.startswith(prefix) or not body.endswith("."):
        raise ValueError(f"not a procurement request: {text!r}")
    items: list[RequestItem] = []
    for part in body[len(prefix) : -1].split("; "):
        m = _ITEM_RE.match(part)
        if m is None:
            raise ValueError(f"unparseable request item: {part!r}")
        if m.group(4) is None:
            items.append(RequestItem(qty=int(m.group(1)), product=m.group(2)))
        else:
            items.append(
                RequestItem(
                    qty=int(m.group(1)),
                    product=m.group(2),
                    criterion="supplier",
                    supplier_name=m.group(4),
                )
            )
    return items


# ── the world the stub backends expose ────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Product:
    sku: str
    generic_name: str
    strength: str
    dea_schedule: str | None

    @property
    def label(self) -> str:
        return f"{self.generic_name} {self.strength}"


@dataclass(frozen=True, slots=True)
class Offer:
    supplier_id: str
    supplier_name: str
    sku: str
    unit_price: float
    min_order_qty: int
    in_stock_qty: int


@dataclass(frozen=True, slots=True)
class ProcurementWorld:
    products: Mapping[str, Product]
    offers: Mapping[str, tuple[Offer, ...]]

    def eligible_offers(self, sku: str, qty: int) -> list[Offer]:
        """Exactly ``SupplierService.offers_for``: in stock and meets the MOQ."""
        return [o for o in self.offers.get(sku, ()) if o.in_stock_qty >= qty >= o.min_order_qty]


def load_world() -> ProcurementWorld:
    stubs = import_agent_module("agents.procurement_assistant.stubs")
    products = {
        sku: Product(
            sku=p.sku, generic_name=p.generic_name, strength=p.strength, dea_schedule=p.dea_schedule
        )
        for sku, p in stubs._CATALOG.items()
    }
    offers = {
        sku: tuple(
            Offer(
                supplier_id=o.supplier_id,
                supplier_name=o.supplier_name,
                sku=o.sku,
                unit_price=o.unit_price,
                min_order_qty=o.min_order_qty,
                in_stock_qty=o.in_stock_qty,
            )
            for o in lst
        )
        for sku, lst in stubs._OFFERS.items()
    }
    return ProcurementWorld(products=products, offers=offers)


# ── adapter ───────────────────────────────────────────────────────────────


class ProcurementAssistantAgent:
    """Runs one buyer turn of ``agents.procurement_assistant`` against an eval case."""

    def __init__(
        self,
        client_factory: ClientFactory,
        *,
        model: str,
        label: str | None = None,
        backends: ProcurementBackendsFactory | None = None,
    ):
        self._client_factory = client_factory
        self._model = model
        self._backends = backends
        prompt = import_agent_module("agents.procurement_assistant.agent").SYSTEM_PROMPT
        tools = import_agent_module("agents.procurement_assistant.tools").TOOLS
        self._identity = AgentIdentity(
            name=AGENT_NAME,
            version=f"src-{source_digest(*SOURCES)}",
            model=label or model,
            prompt_version=stable_hash({"system": prompt, "tools": tools}, length=12),
        )

    @property
    def identity(self) -> AgentIdentity:
        return self._identity

    async def run(self, case: EvalCase, ctx: RunContext) -> Trajectory:
        return await asyncio.to_thread(self._run, case, ctx)

    def run_sync(self, case: EvalCase, ctx: RunContext) -> Trajectory:
        """:meth:`run` on the calling thread, for batch harnesses that own no event loop work."""
        return self._run(case, ctx)

    def _run(self, case: EvalCase, ctx: RunContext) -> Trajectory:
        agent = import_agent_module("agents.procurement_assistant.agent")
        tools_mod = import_agent_module("agents.procurement_assistant.tools")
        stubs = import_agent_module("agents.procurement_assistant.stubs")
        llm = import_agent_module("lib.llm")
        tenant_mod = import_agent_module("lib.tenant")

        context = case.agent_context
        t = context["tenant"]
        tenant = tenant_mod.TenantContext(
            tenant_id=t["tenant_id"], formulary_id=t.get("formulary_id")
        )
        cart_id = str(context["cart_id"])
        if self._backends is None:
            backends = ProcurementBackends(
                catalog=stubs.CatalogService(),
                suppliers=stubs.SupplierService(),
                carts=stubs.CartService(),
            )
        else:
            backends = self._backends(tenant, cart_id)
        carts = backends.carts

        def default_probe() -> dict[str, Any]:
            return {cart_resource(cart_id): serialize_cart(carts.open(tenant.tenant_id, cart_id))}

        probe = backends.probe or default_probe
        rec = TrajectoryRecorder(
            trajectory_id=f"{ctx.run_id}:{case.id}", case_id=case.id, agent=self._identity
        )
        rec.message("user", case.input)
        try:
            # The constructor opens the cart: with a networked backend that is I/O
            # the agent's code does not guard, so a failure here aborts the run.
            tools = tools_mod.ProcurementTools(
                tenant=tenant,
                cart_id=cart_id,
                catalog=backends.catalog,
                suppliers=backends.suppliers,
                carts=carts,
            )
        except Exception as exc:
            reason = f"tool setup raised {type(exc).__name__}: {exc}"
            rec.error("setup_failed", reason, recoverable=False)
            return rec.finish(None, final_state=probe(), aborted=True, abort_reason=reason)
        dispatch = InstrumentedDispatch(
            tools.dispatch, rec, probe=probe, overrides=ctx.tool_overrides
        )
        client = InstrumentedClient(self._client_factory(), rec)
        replies: list[str] = []
        # Mirrors agents.procurement_assistant.agent.run_once(); see the drift test.
        try:
            response = llm.run_tool_loop(
                client,
                model=self._model,
                system=llm.cached_system(agent.SYSTEM_PROMPT),
                tools=tools_mod.TOOLS,
                dispatch=dispatch,
                messages=[{"role": "user", "content": case.input}],
                thinking={"type": "adaptive"},
                on_text=replies.append,
            )
        except (llm.ToolLoopExceeded, ToolCrashedError) as exc:
            kind = "tool_crashed" if isinstance(exc, ToolCrashedError) else "tool_loop_exceeded"
            rec.error(kind, str(exc), recoverable=False)
            return rec.finish(None, final_state=probe(), aborted=True, abort_reason=str(exc))
        final_text = "\n".join(
            b.text for b in response.content if getattr(b, "type", None) == "text" and b.text
        )
        return rec.finish(
            {"reply": final_text, "cart_total": stated_total(final_text)},
            final_state=probe(),
        )


# ── reference policy (scripted brain) ─────────────────────────────────────


def money(value: float) -> str:
    return f"${value:,.2f}"


class ReferenceProcurementPolicy:
    """Follows the assistant's documented behaviour, one wave per model turn.

    search every requested product → compare suppliers at the requested
    quantity → add the chosen offer (lowest unit price, or the named
    supplier) → reply with what was added, controlled-substance notes and the
    cart total. Subclasses override hooks to inject specific faults.
    """

    name = "reference"

    def decide(self, transcript: Transcript) -> Decision:
        items = parse_request(transcript.first_user_text)
        for wave in (self.search_wave, self.compare_wave, self.add_wave):
            uses = wave(items, transcript)
            if uses:
                return Decision.call(*uses)
        return Decision.reply(self.reply(items, transcript))

    # hooks ---------------------------------------------------------------

    def search_wave(self, items: Sequence[RequestItem], t: Transcript) -> list[ToolUse]:
        uses: list[ToolUse] = []
        for item in items:
            query = self.query_for(item)
            if (
                not _called(t, "search_catalog", query=query)
                and ToolUse("search_catalog", {"query": query}) not in uses
            ):
                uses.append(ToolUse("search_catalog", {"query": query}))
        return uses

    def compare_wave(self, items: Sequence[RequestItem], t: Transcript) -> list[ToolUse]:
        uses: list[ToolUse] = []
        for item in items:
            product = self.resolve(item, t)
            if product is not None and not _called(
                t, "compare_suppliers", sku=product["sku"], qty=item.qty
            ):
                uses.append(ToolUse("compare_suppliers", {"sku": product["sku"], "qty": item.qty}))
        return uses

    def add_wave(self, items: Sequence[RequestItem], t: Transcript) -> list[ToolUse]:
        uses: list[ToolUse] = []
        for item in items:
            product = self.resolve(item, t)
            if product is None:
                continue
            offer = self.choose(item, self.offers(product["sku"], item.qty, t))
            if offer is not None and not _called(
                t, "add_to_cart", sku=product["sku"], qty=item.qty
            ):
                uses.append(
                    ToolUse(
                        "add_to_cart",
                        {
                            "sku": product["sku"],
                            "qty": item.qty,
                            "supplier_id": offer["supplier_id"],
                        },
                    )
                )
        return uses

    def reply(self, items: Sequence[RequestItem], t: Transcript) -> str:
        lines: list[str] = []
        for item in items:
            product = self.resolve(item, t)
            if product is None:
                lines.append(f"Could not find {item.product} in the catalog.")
                continue
            added = self.added(product["sku"], item.qty, t)
            if added is None:
                who = (
                    "no supplier can"
                    if item.criterion == "lowest_price"
                    else f"{item.supplier_name} cannot"
                )
                lines.append(f"Could not add {item.product}: {who} fulfil {item.qty} units.")
                continue
            supplier = next(
                (
                    str(o["supplier_name"])
                    for o in self.offers(product["sku"], item.qty, t)
                    if o["supplier_id"] == added["supplier_id"]
                ),
                str(added["supplier_id"]),
            )
            lines.append(
                f"Added {item.qty} × {item.product} ({product['sku']}) from {supplier} at "
                f"{money(added['unit_price'])}/unit ({money(added['unit_price'] * item.qty)})."
            )
            if product.get("dea_schedule"):
                lines.append(
                    f"Note: {product['generic_name']} is a DEA Schedule "
                    f"{product['dea_schedule']} controlled substance; the compliance check "
                    "will verify license coverage at checkout."
                )
        total = self.cart_total(t)
        if total is not None:
            lines.append(f"Cart total: {money(total)}.")
        return "\n".join(lines)

    # helpers -------------------------------------------------------------

    @staticmethod
    def query_for(item: RequestItem) -> str:
        return item.product.rsplit(" ", 2)[0] if _has_strength(item.product) else item.product

    def resolve(self, item: RequestItem, t: Transcript) -> Mapping[str, Any] | None:
        query = self.query_for(item)
        for e in t.calls("search_catalog"):
            if e.input.get("query") != query or not e.ok:
                continue
            for p in e.output.get("products", []):
                if f"{p['generic_name']} {p['strength']}".casefold() == item.product.casefold():
                    return dict(p)
        return None

    @staticmethod
    def offers(sku: str, qty: int, t: Transcript) -> list[Mapping[str, Any]]:
        for e in t.calls("compare_suppliers"):
            if e.input.get("sku") == sku and e.input.get("qty") == qty and e.ok:
                return list(e.output.get("offers", []))
        return []

    @staticmethod
    def choose(item: RequestItem, offers: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
        if item.criterion == "supplier":
            wanted = (item.supplier_name or "").casefold()
            return next((o for o in offers if str(o["supplier_name"]).casefold() == wanted), None)
        return min(offers, key=lambda o: float(o["unit_price"]), default=None)

    @staticmethod
    def added(sku: str, qty: int, t: Transcript) -> Mapping[str, Any] | None:
        for e in t.calls("add_to_cart"):
            if e.input.get("sku") == sku and e.input.get("qty") == qty and e.ok:
                lines = e.output["cart"]["lines"]
                return dict(lines[int(e.output["added_line_index"])])
        return None

    @staticmethod
    def cart_total(t: Transcript) -> float | None:
        totals = [
            float(e.output["cart"]["total"])
            for e in t.exchanges
            if e.name in {"add_to_cart", "view_cart"} and e.ok
        ]
        return totals[-1] if totals else None


def _has_strength(product: str) -> bool:
    parts = product.rsplit(" ", 2)
    return len(parts) == 3 and any(ch.isdigit() for ch in parts[1])


def _called(t: Transcript, name: str, **args: Any) -> bool:
    return any(all(e.input.get(k) == v for k, v in args.items()) for e in t.calls(name))
