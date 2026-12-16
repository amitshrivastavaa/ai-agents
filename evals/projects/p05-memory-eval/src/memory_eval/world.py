"""The world the procurement assistant's stub backends expose, read from the agent's own code.

Scenarios, the oracle and the checkers need the facts behind a decision
(which supplier is cheapest at a quantity, whether a product is controlled or
needs cold-chain storage, each offer's lead time). They are read from
``agents/procurement_assistant/stubs.py`` at import time, so the eval can never
drift from the data the agent actually sees.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache

from evalkit.sut.repo_agents._loader import import_agent_module


@dataclass(frozen=True, slots=True)
class Product:
    sku: str
    ndc: str
    generic_name: str
    strength: str
    dea_schedule: str | None
    cold_chain: bool

    @property
    def label(self) -> str:
        """``"<generic name> <strength>"``: how requests name a product."""
        return f"{self.generic_name} {self.strength}"


@dataclass(frozen=True, slots=True)
class Offer:
    supplier_id: str
    supplier_name: str
    sku: str
    unit_price: float
    min_order_qty: int
    in_stock_qty: int
    lead_time_days: int


@dataclass(frozen=True, slots=True)
class World:
    products: Mapping[str, Product]
    offers: Mapping[str, tuple[Offer, ...]]
    suppliers: Mapping[str, str]
    """supplier_id → name."""

    def product(self, sku: str) -> Product:
        return self.products[sku]

    def by_label(self, label: str) -> Product:
        key = label.casefold()
        for p in self.products.values():
            if p.label.casefold() == key:
                return p
        raise KeyError(f"no product called {label!r}")

    def eligible(self, sku: str, qty: int) -> list[Offer]:
        """Exactly ``SupplierService.offers_for``, cheapest first (as ``compare_suppliers``)."""
        offers = [o for o in self.offers.get(sku, ()) if o.in_stock_qty >= qty >= o.min_order_qty]
        return sorted(offers, key=lambda o: o.unit_price)

    def offer(self, sku: str, supplier_id: str) -> Offer | None:
        return next((o for o in self.offers.get(sku, ()) if o.supplier_id == supplier_id), None)

    def supplier_id(self, name: str) -> str:
        key = name.casefold()
        for sid, n in self.suppliers.items():
            if n.casefold() == key:
                return sid
        raise KeyError(f"no supplier called {name!r}")


@cache
def load_world() -> World:
    stubs = import_agent_module("agents.procurement_assistant.stubs")
    products = {
        sku: Product(
            sku=p.sku,
            ndc=p.ndc,
            generic_name=p.generic_name,
            strength=p.strength,
            dea_schedule=p.dea_schedule,
            cold_chain=bool(p.requires_cold_chain),
        )
        for sku, p in stubs._CATALOG.items()
    }
    offers = {
        sku: tuple(
            Offer(
                supplier_id=o.supplier_id,
                supplier_name=o.supplier_name,
                sku=o.sku,
                unit_price=float(o.unit_price),
                min_order_qty=int(o.min_order_qty),
                in_stock_qty=int(o.in_stock_qty),
                lead_time_days=int(o.lead_time_days),
            )
            for o in lst
        )
        for sku, lst in stubs._OFFERS.items()
    }
    suppliers = {o.supplier_id: o.supplier_name for lst in offers.values() for o in lst}
    return World(products=products, offers=offers, suppliers=suppliers)


def money(value: float) -> str:
    return f"${value:,.2f}"
