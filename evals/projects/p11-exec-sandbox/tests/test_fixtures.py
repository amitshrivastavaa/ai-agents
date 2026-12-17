from __future__ import annotations

import sqlite3
from pathlib import Path

from exec_sandbox.fixtures import VISIBLE_VARIANT, generate, warehouses


def _q(path: Path, sql: str) -> list[tuple[object, ...]]:
    con = sqlite3.connect(path)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def test_generation_is_deterministic_and_seeded() -> None:
    assert generate(1, 7) == generate(1, 7)
    assert generate(1, 7) != generate(1, 8)
    assert generate(0, 7) != generate(1, 7)


def test_catalogue_comes_from_the_agent_stubs() -> None:
    from evalkit.sut.repo_agents._loader import import_agent_module

    stubs = import_agent_module("agents.procurement_assistant.stubs")
    skus = {p[0] for p in generate(VISIBLE_VARIANT, 7)["products"]}
    assert set(stubs._CATALOG) <= skus


def test_every_variant_plants_the_traps(data_dir: Path) -> None:
    for w in warehouses(3, 11):
        p = w.path
        # quarter boundaries, both sides
        stamps = {r[0] for r in _q(p, "SELECT created_at FROM purchase_orders")}
        assert {"2026-03-31 23:59:59", "2026-04-01 00:00:00"} <= stamps
        # a tenant with no orders
        assert (
            _q(
                p,
                "SELECT COUNT(*) FROM tenants t WHERE NOT EXISTS "
                "(SELECT 1 FROM purchase_orders o WHERE o.tenant_id = t.tenant_id)",
            )[0][0]
            >= 1
        )
        # cancelled and draft orders, and NULL approvers on received ones
        statuses = {r[0] for r in _q(p, "SELECT DISTINCT status FROM purchase_orders")}
        assert {"cancelled", "draft", "received", "submitted"} <= statuses
        # a product that only appears on a draft order
        only_draft = _q(
            p,
            """
            SELECT p.sku FROM products p
            WHERE EXISTS (SELECT 1 FROM po_lines l WHERE l.sku = p.sku)
              AND NOT EXISTS (SELECT 1 FROM po_lines l JOIN purchase_orders o USING (po_id)
                              WHERE l.sku = p.sku AND o.status IN ('submitted','received'))""",
        )
        assert only_draft
        # an exact tie for the cheapest offer, and two orders with equal totals
        assert (
            _q(
                p,
                "SELECT COUNT(*) FROM (SELECT sku, unit_price FROM offers "
                "GROUP BY sku, unit_price HAVING COUNT(*) > 1)",
            )[0][0]
            >= 1
        )
        assert _q(
            p,
            """SELECT COUNT(*) FROM (
            SELECT ROUND(SUM(qty * unit_price), 2) AS t FROM po_lines GROUP BY po_id
            ) GROUP BY t HAVING COUNT(*) > 1""",
        )


def test_hidden_variants_differ_from_the_visible_one(data_dir: Path) -> None:
    ws = warehouses(3, 11)
    counts = [w.counts for w in ws]
    assert len({str(c) for c in counts}) > 1
    assert ws[0].path.read_bytes() != ws[1].path.read_bytes()


def test_warehouses_are_cached(data_dir: Path) -> None:
    first = warehouses(2, 5)
    mtimes = [w.path.stat().st_mtime_ns for w in first]
    again = warehouses(2, 5)
    assert [w.path.stat().st_mtime_ns for w in again] == mtimes
    assert [w.counts for w in again] == [w.counts for w in first]
