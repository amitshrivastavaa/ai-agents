"""The mock backend's HTTP surface: the services behind the agents' tools.

The repository's agents call in-memory stubs (``agents/*/stubs.py``) whose
docstrings say to swap in the production clients. This is that production
surface as an HTTP API, one endpoint per stub method, so a client of it is a
drop-in replacement for the stubs and the agents run unmodified on top.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class Endpoint:
    id: str
    service: Literal["catalog", "suppliers", "carts", "drugs", "licenses", "inventory"]
    method: Literal["GET", "PUT", "POST"]
    template: str
    agent: Literal["procurement", "compliance"]
    stub: str
    """The stub method this endpoint serves."""
    tools: tuple[str, ...]
    """Agent tools (or setup steps) whose execution calls this endpoint."""
    write: bool = False
    paged: bool = False


ENDPOINTS: dict[str, Endpoint] = {
    e.id: e
    for e in (
        Endpoint(
            "catalog.search",
            "catalog",
            "GET",
            "/v1/catalog/search",
            "procurement",
            "CatalogService.search",
            ("search_catalog",),
            paged=True,
        ),
        Endpoint(
            "catalog.product",
            "catalog",
            "GET",
            "/v1/catalog/products/{sku}",
            "procurement",
            "CatalogService.get",
            ("get_product_details",),
        ),
        Endpoint(
            "suppliers.offers",
            "suppliers",
            "GET",
            "/v1/suppliers/offers",
            "procurement",
            "SupplierService.offers_for",
            ("compare_suppliers", "add_to_cart"),
        ),
        Endpoint(
            "carts.open",
            "carts",
            "PUT",
            "/v1/carts/{cart_id}",
            "procurement",
            "CartService.open",
            ("<setup>", "view_cart"),
        ),
        Endpoint(
            "carts.lines",
            "carts",
            "POST",
            "/v1/carts/{cart_id}/lines",
            "procurement",
            "CartService.add_line",
            ("add_to_cart",),
            write=True,
        ),
        Endpoint(
            "drugs.lookup",
            "drugs",
            "GET",
            "/v1/drugs/{sku_or_ndc}",
            "compliance",
            "DrugMaster.lookup",
            ("lookup_drug",),
        ),
        Endpoint(
            "licenses.list",
            "licenses",
            "GET",
            "/v1/licenses",
            "compliance",
            "LicenseRegistry.get_many",
            ("check_license_coverage",),
        ),
        Endpoint(
            "inventory.expiry",
            "inventory",
            "GET",
            "/v1/inventory/{sku}/expiry",
            "compliance",
            "InventoryService.days_to_expiry",
            ("check_lot_expiry",),
        ),
    )
}


def match_endpoint(method: str, path: str) -> tuple[Endpoint, dict[str, str]] | None:
    """Resolve ``method path`` to an endpoint and its path parameters."""
    parts = [p for p in path.split("/") if p]
    for endpoint in ENDPOINTS.values():
        if endpoint.method != method.upper():
            continue
        tpl = [p for p in endpoint.template.split("/") if p]
        if len(tpl) != len(parts):
            continue
        params: dict[str, str] = {}
        for t, p in zip(tpl, parts, strict=True):
            if t.startswith("{") and t.endswith("}"):
                params[t[1:-1]] = p
            elif t != p:
                break
        else:
            return endpoint, params
    return None


def expand(patterns: tuple[str, ...]) -> tuple[str, ...]:
    """Endpoint ids matched by ``patterns`` (``*``, ``service.*`` or exact ids)."""
    out: list[str] = []
    for endpoint_id in ENDPOINTS:
        for p in patterns:
            if (
                p == "*"
                or p == endpoint_id
                or (p.endswith(".*") and endpoint_id.startswith(p[:-1]))
            ):
                out.append(endpoint_id)
                break
    return tuple(out)
