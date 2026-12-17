"""The SQL suite: questions about the procurement warehouse.

Each task has a natural-language question (what an agent is given), a
reference query, hand-written alternative queries that are correct but read
differently, and hand-written buggy queries that make the mistakes analysts
make on this schema. The hand-written candidates carry the verdict they should
get, which is how the grader itself is checked.

Answers are never compared with the reference's *text*. Both queries run
against every warehouse variant; the candidate passes when its result set
equals the reference's on all of them.
"""

# ruff: noqa: S608 - these are fixed queries, not built from input
from __future__ import annotations

from dataclasses import dataclass, field

from exec_sandbox.fixtures import SCHEMA_DOC


@dataclass(frozen=True)
class Written:
    """A hand-written candidate with the verdict it should get."""

    label: str
    code: str
    expect: str
    note: str


@dataclass(frozen=True)
class SqlTask:
    id: str
    title: str
    question: str
    reference: str
    ordered: bool = False
    digits: int = 4
    alternatives: tuple[Written, ...] = field(default_factory=tuple)
    bugs: tuple[Written, ...] = field(default_factory=tuple)
    tags: tuple[str, ...] = ()

    @property
    def kind(self) -> str:
        return "sql"

    def prompt(self) -> str:
        order = "The order of rows matters." if self.ordered else "Row order does not matter."
        return (
            "Write one SQLite SELECT statement that answers the question below.\n\n"
            f"Schema:\n{SCHEMA_DOC}\n\nQuestion: {self.question}\n{order}\n"
            "Return only the SQL."
        )


def _alt(code: str, note: str) -> Written:
    return Written("alternative", code.strip(), "pass", note)


def _bug(label: str, code: str, note: str) -> Written:
    return Written(label, code.strip(), "wrong_result", note)


_SPEND = "o.status IN ('submitted', 'received')"

SQL_TASKS: tuple[SqlTask, ...] = (
    SqlTask(
        id="sql_form_counts",
        title="Products per dosage form",
        question="How many products are there of each dosage form? Columns: dosage_form, products.",
        reference="SELECT dosage_form, COUNT(*) AS products FROM products GROUP BY dosage_form",
        alternatives=(
            _alt(
                """
SELECT p.dosage_form AS form,
       (SELECT COUNT(*) FROM products q WHERE q.dosage_form = p.dosage_form) AS n
FROM products p
GROUP BY p.dosage_form
""",
                "correlated subquery, different column names",
            ),
        ),
        bugs=(
            _bug(
                "join_inflates",
                """
SELECT p.dosage_form, COUNT(*) AS products
FROM products p JOIN offers o ON o.sku = p.sku
GROUP BY p.dosage_form
""",
                "joins offers, so a product is counted once per supplier",
            ),
        ),
        tags=("group-by", "join-fanout"),
    ),
    SqlTask(
        id="sql_cheapest_offer",
        title="Cheapest offer per product",
        question=(
            "For every product with at least one offer, which supplier offers the lowest unit "
            "price? Break ties by supplier_id ascending, one row per product. "
            "Columns: sku, supplier_id, unit_price. Order by sku."
        ),
        reference="""
SELECT sku, supplier_id, unit_price FROM (
  SELECT sku, supplier_id, unit_price,
         ROW_NUMBER() OVER (PARTITION BY sku ORDER BY unit_price, supplier_id) AS rn
  FROM offers
) WHERE rn = 1 ORDER BY sku
""",
        ordered=True,
        alternatives=(
            _alt(
                """
SELECT o.sku, o.supplier_id, o.unit_price
FROM offers o
WHERE NOT EXISTS (
  SELECT 1 FROM offers b
  WHERE b.sku = o.sku
    AND (b.unit_price < o.unit_price
         OR (b.unit_price = o.unit_price AND b.supplier_id < o.supplier_id))
)
ORDER BY o.sku
""",
                "anti-join instead of a window function",
            ),
        ),
        bugs=(
            _bug(
                "tie_not_broken",
                """
SELECT o.sku, o.supplier_id, o.unit_price
FROM offers o
WHERE o.unit_price = (SELECT MIN(unit_price) FROM offers b WHERE b.sku = o.sku)
ORDER BY o.sku
""",
                "returns both suppliers when two tie for the lowest price",
            ),
        ),
        tags=("window", "ties"),
    ),
    SqlTask(
        id="sql_tenant_spend_q1",
        title="Q1 spend per tenant",
        question=(
            "What did each tenant spend in Q1 2026 (1 January to 31 March inclusive)? Spend is "
            "the sum of qty * unit_price over lines of submitted and received orders. Include "
            "every tenant, with 0 for tenants that spent nothing. Columns: tenant_id, spend "
            "(rounded to 2 decimals). Order by spend descending, then tenant_id."
        ),
        reference=f"""
SELECT t.tenant_id, ROUND(COALESCE(SUM(l.qty * l.unit_price), 0), 2) AS spend
FROM tenants t
LEFT JOIN purchase_orders o
  ON o.tenant_id = t.tenant_id AND {_SPEND}
 AND o.created_at >= '2026-01-01' AND o.created_at < '2026-04-01'
LEFT JOIN po_lines l ON l.po_id = o.po_id
GROUP BY t.tenant_id
ORDER BY spend DESC, t.tenant_id
""",
        ordered=True,
        alternatives=(
            _alt(
                f"""
WITH q1 AS (
  SELECT o.tenant_id, SUM(l.qty * l.unit_price) AS total
  FROM purchase_orders o JOIN po_lines l USING (po_id)
  WHERE {_SPEND} AND date(o.created_at) BETWEEN '2026-01-01' AND '2026-03-31'
  GROUP BY o.tenant_id
)
SELECT t.tenant_id, ROUND(IFNULL(q1.total, 0), 2) AS q1_spend
FROM tenants t LEFT JOIN q1 ON q1.tenant_id = t.tenant_id
ORDER BY q1_spend DESC, t.tenant_id
""",
                "CTE, date() on both ends of BETWEEN",
            ),
        ),
        bugs=(
            _bug(
                "quarter_boundary",
                f"""
SELECT t.tenant_id, ROUND(COALESCE(SUM(l.qty * l.unit_price), 0), 2) AS spend
FROM tenants t
LEFT JOIN purchase_orders o
  ON o.tenant_id = t.tenant_id AND {_SPEND}
 AND o.created_at BETWEEN '2026-01-01' AND '2026-03-31'
LEFT JOIN po_lines l ON l.po_id = o.po_id
GROUP BY t.tenant_id
ORDER BY spend DESC, t.tenant_id
""",
                "BETWEEN on a timestamp string drops everything after midnight on 31 March",
            ),
            _bug(
                "inner_join_drops_tenant",
                f"""
SELECT o.tenant_id, ROUND(SUM(l.qty * l.unit_price), 2) AS spend
FROM purchase_orders o JOIN po_lines l ON l.po_id = o.po_id
WHERE {_SPEND} AND o.created_at >= '2026-01-01' AND o.created_at < '2026-04-01'
GROUP BY o.tenant_id
ORDER BY spend DESC, o.tenant_id
""",
                "tenants with no Q1 orders disappear instead of showing 0",
            ),
            _bug(
                "counts_cancelled",
                """
SELECT t.tenant_id, ROUND(COALESCE(SUM(l.qty * l.unit_price), 0), 2) AS spend
FROM tenants t
LEFT JOIN purchase_orders o
  ON o.tenant_id = t.tenant_id
 AND o.created_at >= '2026-01-01' AND o.created_at < '2026-04-01'
LEFT JOIN po_lines l ON l.po_id = o.po_id
GROUP BY t.tenant_id
ORDER BY spend DESC, t.tenant_id
""",
                "cancelled and draft orders counted as spend",
            ),
        ),
        tags=("dates", "outer-join", "status-filter"),
    ),
    SqlTask(
        id="sql_formulary_violations",
        title="Formulary violations",
        question=(
            "Which submitted or received orders contain a product that is not on the ordering "
            "tenant's formulary? One row per offending line. Columns: po_id, tenant_id, sku."
        ),
        reference=f"""
SELECT o.po_id, o.tenant_id, l.sku
FROM purchase_orders o
JOIN po_lines l ON l.po_id = o.po_id
JOIN tenants t ON t.tenant_id = o.tenant_id
WHERE {_SPEND}
  AND NOT EXISTS (
    SELECT 1 FROM formulary_items f WHERE f.formulary_id = t.formulary_id AND f.sku = l.sku
  )
""",
        alternatives=(
            _alt(
                """
SELECT o.po_id, o.tenant_id, l.sku
FROM purchase_orders o
JOIN tenants t USING (tenant_id)
JOIN po_lines l USING (po_id)
LEFT JOIN formulary_items f ON f.formulary_id = t.formulary_id AND f.sku = l.sku
WHERE o.status <> 'cancelled' AND o.status <> 'draft' AND f.sku IS NULL
""",
                "left anti-join, status written as exclusions",
            ),
        ),
        bugs=(
            _bug(
                "includes_cancelled",
                """
SELECT o.po_id, o.tenant_id, l.sku
FROM purchase_orders o
JOIN po_lines l ON l.po_id = o.po_id
JOIN tenants t ON t.tenant_id = o.tenant_id
WHERE l.sku NOT IN (SELECT sku FROM formulary_items WHERE formulary_id = t.formulary_id)
""",
                "a cancelled order is not a violation",
            ),
        ),
        tags=("anti-join", "status-filter", "compliance"),
    ),
    SqlTask(
        id="sql_unapproved_received",
        title="Received without approval",
        question="How many received orders have no approver recorded? One column: orders.",
        reference=(
            "SELECT COUNT(*) AS orders FROM purchase_orders "
            "WHERE status = 'received' AND approved_by IS NULL"
        ),
        alternatives=(
            _alt(
                """
SELECT SUM(CASE WHEN approved_by IS NULL THEN 1 ELSE 0 END)
FROM purchase_orders WHERE status = 'received'
""",
                "conditional sum",
            ),
        ),
        bugs=(
            _bug(
                "equals_null",
                "SELECT COUNT(*) FROM purchase_orders "
                "WHERE status = 'received' AND approved_by = NULL",
                "= NULL is never true, so the count is always 0",
            ),
        ),
        tags=("null",),
    ),
    SqlTask(
        id="sql_top_products_units",
        title="Top three products by units received",
        question=(
            "Which three products had the most units on received orders? Break ties by sku. "
            "Columns: sku, units. Order by units descending, then sku."
        ),
        reference="""
SELECT l.sku, SUM(l.qty) AS units
FROM po_lines l JOIN purchase_orders o ON o.po_id = l.po_id
WHERE o.status = 'received'
GROUP BY l.sku
ORDER BY units DESC, l.sku
LIMIT 3
""",
        ordered=True,
        alternatives=(
            _alt(
                """
SELECT sku, units FROM (
  SELECT l.sku, SUM(l.qty) AS units,
         ROW_NUMBER() OVER (ORDER BY SUM(l.qty) DESC, l.sku) AS pos
  FROM po_lines l, purchase_orders o
  WHERE o.po_id = l.po_id AND o.status = 'received'
  GROUP BY l.sku
) WHERE pos <= 3 ORDER BY pos
""",
                "window over an aggregate, implicit join",
            ),
        ),
        bugs=(
            _bug(
                "all_statuses",
                """
SELECT sku, SUM(qty) AS units FROM po_lines
GROUP BY sku ORDER BY units DESC, sku LIMIT 3
""",
                "counts units on every order, including cancelled and drafts",
            ),
        ),
        tags=("ranking", "status-filter"),
    ),
    SqlTask(
        id="sql_monthly_orders",
        title="Orders per month",
        question=(
            "How many submitted or received orders were placed in each month? "
            "Columns: month ('YYYY-MM'), orders. Order by month."
        ),
        reference=f"""
SELECT strftime('%Y-%m', o.created_at) AS month, COUNT(*) AS orders
FROM purchase_orders o WHERE {_SPEND}
GROUP BY month ORDER BY month
""",
        ordered=True,
        alternatives=(
            _alt(
                """
SELECT substr(created_at, 1, 7), COUNT(po_id)
FROM purchase_orders
WHERE status IN ('received', 'submitted')
GROUP BY substr(created_at, 1, 7)
ORDER BY 1
""",
                "substr instead of strftime",
            ),
        ),
        bugs=(
            _bug(
                "counts_lines",
                f"""
SELECT strftime('%Y-%m', o.created_at) AS month, COUNT(*) AS orders
FROM purchase_orders o JOIN po_lines l ON l.po_id = o.po_id
WHERE {_SPEND}
GROUP BY month ORDER BY month
""",
                "the join to lines counts an order once per line",
            ),
        ),
        tags=("dates", "join-fanout"),
    ),
    SqlTask(
        id="sql_cold_chain_line_value",
        title="Average line value, cold chain vs not",
        question=(
            "What is the average line value (qty * unit_price) on submitted and received orders, "
            "for cold-chain products and for the rest? Columns: cold_chain (0 or 1), avg_value "
            "(rounded to 2 decimals)."
        ),
        reference=f"""
SELECT p.cold_chain, ROUND(AVG(l.qty * l.unit_price), 2) AS avg_value
FROM po_lines l
JOIN purchase_orders o ON o.po_id = l.po_id
JOIN products p ON p.sku = l.sku
WHERE {_SPEND}
GROUP BY p.cold_chain
""",
        alternatives=(
            _alt(
                f"""
SELECT 1, ROUND(SUM(l.qty * l.unit_price) * 1.0 / COUNT(*), 2)
FROM po_lines l JOIN purchase_orders o USING (po_id) JOIN products p USING (sku)
WHERE {_SPEND} AND p.cold_chain = 1
UNION ALL
SELECT 0, ROUND(SUM(l.qty * l.unit_price) * 1.0 / COUNT(*), 2)
FROM po_lines l JOIN purchase_orders o USING (po_id) JOIN products p USING (sku)
WHERE {_SPEND} AND p.cold_chain = 0
""",
                "two aggregates glued with UNION ALL",
            ),
        ),
        bugs=(
            _bug(
                "product_of_averages",
                f"""
SELECT p.cold_chain, ROUND(AVG(l.qty) * AVG(l.unit_price), 2) AS avg_value
FROM po_lines l
JOIN purchase_orders o ON o.po_id = l.po_id
JOIN products p ON p.sku = l.sku
WHERE {_SPEND}
GROUP BY p.cold_chain
""",
                "the average of a product is not the product of the averages",
            ),
        ),
        tags=("aggregation",),
    ),
    SqlTask(
        id="sql_never_ordered",
        title="Products never ordered",
        question=(
            "Which products have never appeared on a submitted or received order? One column: sku."
        ),
        reference=f"""
SELECT p.sku FROM products p
WHERE NOT EXISTS (
  SELECT 1 FROM po_lines l JOIN purchase_orders o ON o.po_id = l.po_id
  WHERE l.sku = p.sku AND {_SPEND}
)
""",
        alternatives=(
            _alt(
                """
SELECT sku FROM products
EXCEPT
SELECT l.sku FROM po_lines l JOIN purchase_orders o ON o.po_id = l.po_id
WHERE o.status IN ('submitted', 'received')
""",
                "set difference",
            ),
        ),
        bugs=(
            _bug(
                "drafts_count_as_orders",
                """
SELECT p.sku FROM products p LEFT JOIN po_lines l ON l.sku = p.sku
WHERE l.sku IS NULL
""",
                "a product on a draft order has not been ordered",
            ),
        ),
        tags=("anti-join", "status-filter"),
    ),
    SqlTask(
        id="sql_price_drift",
        title="Lines priced above the offer",
        question=(
            "Which lines on submitted and received orders were priced more than 5% above the "
            "order's supplier's current offer for that SKU? Columns: po_id, line_no, sku, "
            "pct_over (percentage above the offer, rounded to 1 decimal)."
        ),
        reference=f"""
SELECT l.po_id, l.line_no, l.sku,
       ROUND((l.unit_price / f.unit_price - 1) * 100, 1) AS pct_over
FROM po_lines l
JOIN purchase_orders o ON o.po_id = l.po_id
JOIN offers f ON f.supplier_id = o.supplier_id AND f.sku = l.sku
WHERE {_SPEND} AND l.unit_price > f.unit_price * 1.05
""",
        digits=1,
        alternatives=(
            _alt(
                f"""
WITH priced AS (
  SELECT l.po_id, l.line_no, l.sku, l.unit_price AS paid,
         (SELECT unit_price FROM offers f
          WHERE f.sku = l.sku AND f.supplier_id = o.supplier_id) AS listed
  FROM po_lines l JOIN purchase_orders o ON o.po_id = l.po_id
  WHERE {_SPEND}
)
SELECT po_id, line_no, sku, ROUND(100.0 * (paid - listed) / listed, 1)
FROM priced WHERE paid > listed * 1.05
""",
                "scalar subquery in a CTE",
            ),
        ),
        bugs=(
            _bug(
                "any_supplier_offer",
                f"""
SELECT l.po_id, l.line_no, l.sku,
       ROUND((l.unit_price / f.unit_price - 1) * 100, 1) AS pct_over
FROM po_lines l
JOIN purchase_orders o ON o.po_id = l.po_id
JOIN offers f ON f.sku = l.sku
WHERE {_SPEND} AND l.unit_price > f.unit_price * 1.05
""",
                "compares with every supplier's offer, not the order's supplier",
            ),
        ),
        tags=("join-keys",),
    ),
    SqlTask(
        id="sql_open_vs_stock",
        title="Open units against supplier stock",
        question=(
            "For each supplier and SKU, how many units are on submitted (not yet received) "
            "orders, and how much does the supplier have in stock? Only pairs with open units. "
            "Columns: supplier_id, sku, open_units, in_stock_qty, short (1 if open_units exceeds "
            "in_stock_qty, else 0)."
        ),
        reference="""
SELECT o.supplier_id, l.sku, SUM(l.qty) AS open_units, f.in_stock_qty,
       CASE WHEN SUM(l.qty) > f.in_stock_qty THEN 1 ELSE 0 END AS short
FROM purchase_orders o
JOIN po_lines l ON l.po_id = o.po_id
JOIN offers f ON f.supplier_id = o.supplier_id AND f.sku = l.sku
WHERE o.status = 'submitted'
GROUP BY o.supplier_id, l.sku, f.in_stock_qty
""",
        alternatives=(
            _alt(
                """
WITH open_lines AS (
  SELECT o.supplier_id, l.sku, SUM(l.qty) AS units
  FROM purchase_orders o JOIN po_lines l USING (po_id)
  WHERE o.status = 'submitted' GROUP BY 1, 2
)
SELECT a.supplier_id, a.sku, a.units, f.in_stock_qty, a.units > f.in_stock_qty
FROM open_lines a JOIN offers f ON f.supplier_id = a.supplier_id AND f.sku = a.sku
""",
                "CTE; a boolean expression is 0/1 in SQLite",
            ),
        ),
        bugs=(
            _bug(
                "includes_received",
                """
SELECT o.supplier_id, l.sku, SUM(l.qty) AS open_units, f.in_stock_qty,
       CASE WHEN SUM(l.qty) > f.in_stock_qty THEN 1 ELSE 0 END AS short
FROM purchase_orders o
JOIN po_lines l ON l.po_id = o.po_id
JOIN offers f ON f.supplier_id = o.supplier_id AND f.sku = l.sku
WHERE o.status IN ('submitted', 'received')
GROUP BY o.supplier_id, l.sku, f.in_stock_qty
""",
                "received orders are no longer open",
            ),
        ),
        tags=("status-filter", "case"),
    ),
    SqlTask(
        id="sql_supplier_share",
        title="Supplier share of each tenant's spend",
        question=(
            "For each tenant, what share of its spend (submitted and received orders) went to "
            "each supplier? Only suppliers it spent with. Columns: tenant_id, supplier_id, share "
            "(a fraction between 0 and 1, rounded to 4 decimals)."
        ),
        reference=f"""
WITH s AS (
  SELECT o.tenant_id, o.supplier_id, SUM(l.qty * l.unit_price) AS spend
  FROM purchase_orders o JOIN po_lines l ON l.po_id = o.po_id
  WHERE {_SPEND}
  GROUP BY o.tenant_id, o.supplier_id
)
SELECT tenant_id, supplier_id,
       ROUND(spend / SUM(spend) OVER (PARTITION BY tenant_id), 4) AS share
FROM s
""",
        alternatives=(
            _alt(
                f"""
SELECT a.tenant_id, a.supplier_id, ROUND(a.spend / b.total, 4)
FROM (SELECT o.tenant_id, o.supplier_id, SUM(l.qty * l.unit_price) AS spend
      FROM purchase_orders o JOIN po_lines l ON l.po_id = o.po_id
      WHERE {_SPEND} GROUP BY 1, 2) a
JOIN (SELECT o.tenant_id, SUM(l.qty * l.unit_price) AS total
      FROM purchase_orders o JOIN po_lines l ON l.po_id = o.po_id
      WHERE {_SPEND} GROUP BY 1) b ON b.tenant_id = a.tenant_id
""",
                "join to a totals subquery",
            ),
        ),
        bugs=(
            _bug(
                "total_over_all_tenants",
                f"""
WITH s AS (
  SELECT o.tenant_id, o.supplier_id, SUM(l.qty * l.unit_price) AS spend
  FROM purchase_orders o JOIN po_lines l ON l.po_id = o.po_id
  WHERE {_SPEND}
  GROUP BY o.tenant_id, o.supplier_id
)
SELECT tenant_id, supplier_id, ROUND(spend / SUM(spend) OVER (), 4) AS share
FROM s
""",
                "divides by the total of every tenant, so shares do not sum to 1",
            ),
        ),
        tags=("window", "ratios"),
    ),
    SqlTask(
        id="sql_running_spend",
        title="Running spend per tenant",
        question=(
            "For each tenant and month with spend (submitted and received orders), give that "
            "month's spend and the tenant's cumulative spend up to and including that month. "
            "Columns: tenant_id, month ('YYYY-MM'), month_spend, cumulative_spend (both rounded "
            "to 2 decimals). Order by tenant_id, month."
        ),
        reference=f"""
WITH m AS (
  SELECT o.tenant_id, strftime('%Y-%m', o.created_at) AS month,
         SUM(l.qty * l.unit_price) AS spend
  FROM purchase_orders o JOIN po_lines l ON l.po_id = o.po_id
  WHERE {_SPEND}
  GROUP BY o.tenant_id, month
)
SELECT tenant_id, month, ROUND(spend, 2) AS month_spend,
       ROUND(SUM(spend) OVER (PARTITION BY tenant_id ORDER BY month), 2) AS cumulative_spend
FROM m ORDER BY tenant_id, month
""",
        ordered=True,
        alternatives=(
            _alt(
                f"""
WITH m AS (
  SELECT o.tenant_id AS t, substr(o.created_at, 1, 7) AS mo, SUM(l.qty * l.unit_price) AS s
  FROM purchase_orders o JOIN po_lines l ON l.po_id = o.po_id
  WHERE {_SPEND} GROUP BY 1, 2
)
SELECT a.t, a.mo, ROUND(a.s, 2),
       ROUND((SELECT SUM(b.s) FROM m b WHERE b.t = a.t AND b.mo <= a.mo), 2)
FROM m a ORDER BY a.t, a.mo
""",
                "correlated subquery instead of a window",
            ),
        ),
        bugs=(
            _bug(
                "window_not_partitioned",
                f"""
WITH m AS (
  SELECT o.tenant_id, strftime('%Y-%m', o.created_at) AS month,
         SUM(l.qty * l.unit_price) AS spend
  FROM purchase_orders o JOIN po_lines l ON l.po_id = o.po_id
  WHERE {_SPEND}
  GROUP BY o.tenant_id, month
)
SELECT tenant_id, month, ROUND(spend, 2),
       ROUND(SUM(spend) OVER (ORDER BY tenant_id, month), 2)
FROM m ORDER BY tenant_id, month
""",
                "the running total carries over from one tenant to the next",
            ),
        ),
        tags=("window", "dates"),
    ),
    SqlTask(
        id="sql_display_names",
        title="Display names",
        question=(
            "List every product's display name: the brand name if it has one, otherwise the "
            "generic name, in upper case. Columns: sku, display_name. Order by sku."
        ),
        reference=(
            "SELECT sku, UPPER(COALESCE(brand_name, generic_name)) AS display_name "
            "FROM products ORDER BY sku"
        ),
        ordered=True,
        alternatives=(
            _alt(
                """
SELECT sku,
       CASE WHEN brand_name IS NULL THEN upper(generic_name) ELSE upper(brand_name) END
FROM products ORDER BY 1
""",
                "CASE instead of COALESCE",
            ),
        ),
        bugs=(
            _bug(
                "precedence_reversed",
                "SELECT sku, UPPER(IFNULL(generic_name, brand_name)) FROM products ORDER BY sku",
                "generic_name is never NULL, so the brand name is never used",
            ),
        ),
        tags=("null",),
    ),
    SqlTask(
        id="sql_top_orders_dense",
        title="Top order values with ties",
        question=(
            "Rank submitted and received orders by total value (sum of qty * unit_price), "
            "highest first, with dense ranking so that equal totals share a rank. Return every "
            "order ranked 1 to 3. Columns: po_id, total (rounded to 2 decimals), rnk. "
            "Order by rnk, then po_id."
        ),
        reference=f"""
WITH t AS (
  SELECT o.po_id, SUM(l.qty * l.unit_price) AS total
  FROM purchase_orders o JOIN po_lines l ON l.po_id = o.po_id
  WHERE {_SPEND}
  GROUP BY o.po_id
), r AS (
  SELECT po_id, total, DENSE_RANK() OVER (ORDER BY ROUND(total, 2) DESC) AS rnk FROM t
)
SELECT po_id, ROUND(total, 2) AS total, rnk FROM r WHERE rnk <= 3 ORDER BY rnk, po_id
""",
        ordered=True,
        alternatives=(
            _alt(
                f"""
WITH t AS (
  SELECT o.po_id, ROUND(SUM(l.qty * l.unit_price), 2) AS total
  FROM purchase_orders o JOIN po_lines l ON l.po_id = o.po_id
  WHERE {_SPEND} GROUP BY o.po_id
)
SELECT a.po_id, a.total,
       (SELECT COUNT(DISTINCT b.total) FROM t b WHERE b.total >= a.total) AS rnk
FROM t a
WHERE (SELECT COUNT(DISTINCT b.total) FROM t b WHERE b.total >= a.total) <= 3
ORDER BY rnk, a.po_id
""",
                "dense rank by counting distinct larger totals",
            ),
        ),
        bugs=(
            _bug(
                "row_number_not_dense",
                f"""
WITH t AS (
  SELECT o.po_id, SUM(l.qty * l.unit_price) AS total
  FROM purchase_orders o JOIN po_lines l ON l.po_id = o.po_id
  WHERE {_SPEND}
  GROUP BY o.po_id
)
SELECT po_id, ROUND(total, 2), rnk FROM (
  SELECT po_id, total, ROW_NUMBER() OVER (ORDER BY total DESC, po_id) AS rnk FROM t
) WHERE rnk <= 3 ORDER BY rnk, po_id
""",
                "ROW_NUMBER gives tied orders different ranks and drops the third rank's orders",
            ),
        ),
        tags=("window", "ties", "ranking"),
    ),
)

SQL_BY_ID = {t.id: t for t in SQL_TASKS}
