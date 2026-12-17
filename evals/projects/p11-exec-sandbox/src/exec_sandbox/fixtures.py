"""The procurement warehouse: deterministic SQLite fixtures for the SQL suite.

Products, suppliers, offers and formularies come from the procurement
assistant's own stubs (``agents/procurement_assistant/stubs.py``), so a query
graded here is a query that would run against that agent's data. Orders are
generated from a seed.

Each variant is a separate database. Variant 0 is *visible*: a candidate may
see it, and the tasks' examples come from it. Variants 1.. are *hidden* and
differ in everything a query should not depend on: row counts, prices, dates,
which tenant spends most. A query that only reproduces variant 0's answer
fails on them.

Every variant plants the same traps, because they are where real queries go
wrong:

- cancelled and draft orders that must not count as spend;
- orders on quarter boundaries (``23:59:59`` on the last day, ``00:00:00`` on
  the first), so off-by-one date ranges change the answer;
- a tenant with no orders at all (an inner join drops it);
- ``NULL`` approvers and ``NULL`` brand names (``= NULL`` and ``NOT IN`` with
  NULLs);
- exact ties in totals, so a ranking needs its stated tie-break;
- orders for a controlled substance from a tenant whose formulary excludes it.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from evalkit.config import get_settings
from evalkit.hashing import rng
from evalkit.sut.repo_agents._loader import import_agent_module, source_digest

VISIBLE_VARIANT = 0
DEFAULT_HIDDEN = 4
SCHEMA_VERSION = "procurement-warehouse@1"

SCHEMA = """
CREATE TABLE tenants (
    tenant_id     TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    region        TEXT NOT NULL,
    formulary_id  TEXT NOT NULL
);
CREATE TABLE products (
    sku           TEXT PRIMARY KEY,
    ndc           TEXT NOT NULL,
    generic_name  TEXT NOT NULL,
    brand_name    TEXT,
    strength      TEXT NOT NULL,
    dosage_form   TEXT NOT NULL,
    pack_size     INTEGER NOT NULL,
    dea_schedule  TEXT,
    cold_chain    INTEGER NOT NULL
);
CREATE TABLE suppliers (
    supplier_id   TEXT PRIMARY KEY,
    name          TEXT NOT NULL
);
CREATE TABLE offers (
    supplier_id     TEXT NOT NULL REFERENCES suppliers(supplier_id),
    sku             TEXT NOT NULL REFERENCES products(sku),
    unit_price      REAL NOT NULL,
    min_order_qty   INTEGER NOT NULL,
    in_stock_qty    INTEGER NOT NULL,
    lead_time_days  INTEGER NOT NULL,
    PRIMARY KEY (supplier_id, sku)
);
CREATE TABLE formulary_items (
    formulary_id  TEXT NOT NULL,
    sku           TEXT NOT NULL REFERENCES products(sku),
    PRIMARY KEY (formulary_id, sku)
);
CREATE TABLE purchase_orders (
    po_id         INTEGER PRIMARY KEY,
    tenant_id     TEXT NOT NULL REFERENCES tenants(tenant_id),
    supplier_id   TEXT NOT NULL REFERENCES suppliers(supplier_id),
    status        TEXT NOT NULL CHECK (status IN ('draft','submitted','received','cancelled')),
    created_at    TEXT NOT NULL,
    approved_by   TEXT
);
CREATE TABLE po_lines (
    po_id         INTEGER NOT NULL REFERENCES purchase_orders(po_id),
    line_no       INTEGER NOT NULL,
    sku           TEXT NOT NULL REFERENCES products(sku),
    qty           INTEGER NOT NULL,
    unit_price    REAL NOT NULL,
    PRIMARY KEY (po_id, line_no)
);
"""

SCHEMA_DOC = """\
tenants(tenant_id, name, region, formulary_id)
products(sku, ndc, generic_name, brand_name NULL, strength, dosage_form, pack_size,
         dea_schedule NULL, cold_chain 0/1)
suppliers(supplier_id, name)
offers(supplier_id, sku, unit_price, min_order_qty, in_stock_qty, lead_time_days)
formulary_items(formulary_id, sku)          -- the SKUs a formulary approves
purchase_orders(po_id, tenant_id, supplier_id, status, created_at 'YYYY-MM-DD HH:MM:SS',
                approved_by NULL)           -- status: draft | submitted | received | cancelled
po_lines(po_id, line_no, sku, qty, unit_price)
Spend counts only submitted and received orders. Dates are in 2026."""

# Products beyond the stubs' catalogue, so hidden variants are not limited to five
# SKUs. Shapes follow the stubs' Product.
_EXTRA_PRODUCTS: tuple[tuple[str, str, str, str | None, str, str, int, str | None, int], ...] = (
    ("SKU-ATOR-20-90", "00093-5057-98", "Atorvastatin", "Lipitor", "20 mg", "tablet", 90, None, 0),
    ("SKU-OMEP-20-30", "62175-0136-37", "Omeprazole", None, "20 mg", "capsule", 30, None, 0),
    (
        "SKU-HYDR-10-100",
        "00406-0123-01",
        "Hydrocodone/APAP",
        None,
        "10/325 mg",
        "tablet",
        100,
        "II",
        0,
    ),
    (
        "SKU-ENOX-40-10",
        "00075-0624-10",
        "Enoxaparin",
        "Lovenox",
        "40 mg/0.4 mL",
        "syringe",
        10,
        None,
        1,
    ),
    ("SKU-ALPR-1-100", "00228-2029-10", "Alprazolam", None, "1 mg", "tablet", 100, "IV", 0),
)
_TENANTS: tuple[tuple[str, str, str, str], ...] = (
    ("t_northside", "Northside Clinic", "north", "form_default"),
    ("t_harbor", "Harbor General Hospital", "coast", "form_acute_care"),
    ("t_valley", "Valley Family Practice", "inland", "form_default"),
    ("t_summit", "Summit Urgent Care", "north", "form_default"),
    ("t_bayview", "Bayview Medical Center", "coast", "form_acute_care"),
    ("t_lakeside", "Lakeside Pediatrics", "inland", "form_default"),
)
_APPROVERS = ("a.okafor", "j.lindqvist", "m.reyes", "s.patel")
_YEAR = 2026


@dataclass(frozen=True)
class Warehouse:
    variant: int
    path: Path
    seed: int
    counts: dict[str, int]


def _stubs() -> Any:
    return import_agent_module("agents.procurement_assistant.stubs")


def stubs_digest() -> str:
    return source_digest("agents/procurement_assistant/stubs.py")


def _ts(day: datetime, r: Any) -> str:
    moment = day + timedelta(seconds=r.randint(7 * 3600, 19 * 3600))
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def generate(variant: int, base_seed: int) -> dict[str, list[tuple[Any, ...]]]:
    """All rows of one variant. Pure: the same (variant, seed) gives the same rows."""
    mod = _stubs()
    r = rng(base_seed, "exec-sandbox/warehouse", variant)
    hidden = variant != VISIBLE_VARIANT

    products: list[tuple[Any, ...]] = [
        (
            p.sku,
            p.ndc,
            p.generic_name,
            p.brand_name,
            p.strength,
            p.dosage_form,
            p.pack_size,
            p.dea_schedule,
            int(p.requires_cold_chain),
        )
        for p in mod._CATALOG.values()
    ]
    extra = list(_EXTRA_PRODUCTS)
    if hidden:
        r.shuffle(extra)
        products += extra[: r.randint(2, len(extra))]
    else:
        products += extra[:2]
    skus = [p[0] for p in products]
    controlled = {p[0] for p in products if p[7] is not None}

    suppliers: dict[str, str] = {}
    offers: list[tuple[Any, ...]] = []
    for sku_offers in mod._OFFERS.values():
        for o in sku_offers:
            suppliers[o.supplier_id] = o.supplier_name
            price = o.unit_price
            stock = o.in_stock_qty
            if hidden:
                price = round(price * r.uniform(0.85, 1.2), 2)
                stock = max(0, int(stock * r.uniform(0.2, 1.5)))
            offers.append((o.supplier_id, o.sku, price, o.min_order_qty, stock, o.lead_time_days))
    supplier_ids = sorted(suppliers)
    base_price = {p[0]: 5.0 + 7.5 * i for i, p in enumerate(_EXTRA_PRODUCTS)}
    for sku in skus:
        if any(o[1] == sku for o in offers):
            continue
        for sid in r.sample(supplier_ids, r.randint(1, len(supplier_ids))):
            offers.append(
                (
                    sid,
                    sku,
                    round(base_price[sku] * r.uniform(0.9, 1.15), 2),
                    r.choice([1, 6, 10, 12]),
                    r.randint(0, 900),
                    r.randint(1, 6),
                )
            )
    # A deliberate exact tie for the cheapest offer on one SKU.
    tie_sku = skus[0]
    sku_offers = sorted((o for o in offers if o[1] == tie_sku), key=lambda o: o[2])
    if len(sku_offers) >= 2:
        a, b = sku_offers[0], sku_offers[1]
        offers[offers.index(b)] = (b[0], b[1], a[2], b[3], b[4], b[5])

    formulary_items: list[tuple[Any, ...]] = []
    for fid, items in mod._FORMULARIES.items():
        for sku in sorted(items):
            formulary_items.append((fid, sku))
    for p in extra:
        if p[0] in skus:
            formulary_items.append(("form_acute_care", p[0]))
            if p[7] is None:
                formulary_items.append(("form_default", p[0]))

    tenants = list(_TENANTS)
    if hidden:
        r.shuffle(tenants)
        tenants = tenants[: r.randint(4, len(tenants))]
    else:
        tenants = tenants[:5]
    # The last tenant never orders: an inner join silently loses it.
    idle = tenants[-1][0]
    active = [t for t in tenants if t[0] != idle]
    formulary_of = {t[0]: t[3] for t in tenants}
    approved = {(f, s) for f, s in formulary_items}
    offer_by = {(o[0], o[1]): o for o in offers}
    sellers: dict[str, list[str]] = {}
    for o in offers:
        sellers.setdefault(o[1], []).append(o[0])

    # One product only ever appears on a draft order: "never ordered" must still list it.
    reserved = skus[-1]
    orders: list[tuple[Any, ...]] = []
    lines: list[tuple[Any, ...]] = []
    n_orders = r.randint(90, 150) if hidden else 110
    start = datetime(_YEAR, 1, 1)
    boundaries = [
        datetime(_YEAR, 3, 31, 23, 59, 59),
        datetime(_YEAR, 4, 1, 0, 0, 0),
        datetime(_YEAR, 6, 30, 23, 59, 59),
        datetime(_YEAR, 1, 1, 0, 0, 0),
    ]
    for po_id in range(1, n_orders + 1):
        tenant = r.choice(active)[0]
        if po_id <= len(boundaries):
            created = boundaries[po_id - 1].strftime("%Y-%m-%d %H:%M:%S")
        else:
            created = _ts(start + timedelta(days=r.randint(0, 180)), r)
        status = r.choices(["received", "submitted", "cancelled", "draft"], [55, 25, 12, 8])[0]
        if po_id <= len(boundaries):
            status = "received"
        allowed = [s for s in skus if (formulary_of[tenant], s) in approved and s != reserved]
        pick = r.sample(allowed, min(len(allowed), r.randint(1, 3)))
        supplier = r.choice(sellers[pick[0]])
        pick = [s for s in pick if supplier in sellers[s]]
        approver = None if r.random() < 0.15 else r.choice(_APPROVERS)
        orders.append((po_id, tenant, supplier, status, created, approver))
        for line_no, sku in enumerate(pick, start=1):
            offer = offer_by[(supplier, sku)]
            qty = max(offer[3], r.choice([1, 2, 5, 10, 12, 24, 30, 48]))
            price = offer[2] if r.random() > 0.2 else round(offer[2] * r.uniform(0.9, 1.25), 2)
            lines.append((po_id, line_no, sku, qty, price))

    # Formulary violations: controlled SKUs ordered by a default-formulary tenant.
    default_tenants = [t[0] for t in active if t[3] == "form_default"]
    for k, sku in enumerate(sorted(controlled - {reserved})):
        if not default_tenants or not sellers.get(sku):
            continue
        po_id = len(orders) + 1
        tenant = default_tenants[k % len(default_tenants)]
        supplier = sellers[sku][0]
        created = _ts(start + timedelta(days=r.randint(0, 180)), r)
        orders.append((po_id, tenant, supplier, "submitted", created, r.choice(_APPROVERS)))
        lines.append((po_id, 1, sku, 2, offer_by[(supplier, sku)][2]))
        if k == 0:
            # ...and one that was cancelled, which is not a violation.
            po_id += 1
            orders.append((po_id, tenant, supplier, "cancelled", created, None))
            lines.append((po_id, 1, sku, 1, offer_by[(supplier, sku)][2]))

    if sellers.get(reserved):
        po_id = len(orders) + 1
        acute = [t[0] for t in active if t[3] == "form_acute_care"] or [active[0][0]]
        supplier = sellers[reserved][0]
        created = _ts(start + timedelta(days=r.randint(0, 180)), r)
        orders.append((po_id, acute[0], supplier, "draft", created, None))
        lines.append((po_id, 1, reserved, 5, offer_by[(supplier, reserved)][2]))

    # Two orders whose totals tie exactly, large enough to top the ranking tasks.
    if len(active) >= 2:
        top = max((o for o in offers if o[1] not in controlled), key=lambda o: o[2])
        sku, supplier, price = top[1], top[0], top[2]
        day = start + timedelta(days=r.randint(10, 80))
        for tenant in (active[0][0], active[1][0]):
            po_id = len(orders) + 1
            orders.append((po_id, tenant, supplier, "received", _ts(day, r), r.choice(_APPROVERS)))
            lines.append((po_id, 1, sku, 150, price))

    return {
        "tenants": [t for t in tenants],
        "products": products,
        "suppliers": [(sid, suppliers[sid]) for sid in supplier_ids],
        "offers": offers,
        "formulary_items": sorted(set(formulary_items)),
        "purchase_orders": orders,
        "po_lines": lines,
    }


def build(variant: int, path: Path, base_seed: int) -> Warehouse:
    rows = generate(variant, base_seed)
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with sqlite3.connect(tmp) as con:
        con.executescript(SCHEMA)
        for table, data in rows.items():
            if data:
                marks = ",".join("?" * len(data[0]))
                con.executemany(f"INSERT INTO {table} VALUES ({marks})", data)  # noqa: S608
    con.close()
    tmp.replace(path)
    path.chmod(0o644)
    return Warehouse(
        variant=variant,
        path=path,
        seed=base_seed,
        counts={k: len(v) for k, v in rows.items()},
    )


def warehouse_dir(base_seed: int, data_dir: Path | None = None) -> Path:
    key = f"{SCHEMA_VERSION}-{base_seed}-{stubs_digest()[:10]}"
    path = (data_dir or get_settings().data_dir) / "exec-sandbox" / "warehouse" / key
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o755)
    return path


def warehouses(
    hidden: int = DEFAULT_HIDDEN, base_seed: int | None = None, data_dir: Path | None = None
) -> list[Warehouse]:
    """Variant 0 plus ``hidden`` hidden variants, built once and cached by seed."""
    seed = get_settings().global_seed if base_seed is None else base_seed
    root = warehouse_dir(seed, data_dir)
    out: list[Warehouse] = []
    for variant in range(hidden + 1):
        path = root / f"variant-{variant}.sqlite"
        if path.is_file():
            with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as con:
                counts = {
                    t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]  # noqa: S608
                    for t in generate_tables()
                }
            con.close()
            out.append(Warehouse(variant=variant, path=path, seed=seed, counts=counts))
        else:
            out.append(build(variant, path, seed))
    return out


def generate_tables() -> tuple[str, ...]:
    return (
        "tenants",
        "products",
        "suppliers",
        "offers",
        "formulary_items",
        "purchase_orders",
        "po_lines",
    )


__all__ = [
    "DEFAULT_HIDDEN",
    "SCHEMA",
    "SCHEMA_DOC",
    "VISIBLE_VARIANT",
    "Warehouse",
    "build",
    "generate",
    "warehouses",
]
