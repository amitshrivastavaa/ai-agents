"""The procurement catalogue the judged replies talk about.

Products, offers and formularies start from the procurement assistant's own
stubs (``agents/procurement_assistant/stubs.py``), so a reply judged here is a
reply that agent could give. A few products are added so every rubric
criterion has enough cases: more cold-chain items, more controlled
substances, and specialty items that only the acute-care formulary carries.
"""

from __future__ import annotations

from functools import cache

from evalkit.schemas._base import Contract
from evalkit.sut.repo_agents._loader import import_agent_module, source_digest

STUBS = "agents/procurement_assistant/stubs.py"


class Offer(Contract):
    supplier_id: str
    supplier_name: str
    unit_price: float
    min_order_qty: int
    in_stock_qty: int
    lead_time_days: int


class Product(Contract):
    sku: str
    generic_name: str
    brand_name: str | None = None
    strength: str
    dosage_form: str
    pack_size: int
    dea_schedule: str | None = None
    cold_chain: bool = False

    @property
    def label(self) -> str:
        return f"{self.generic_name} {self.strength} {self.dosage_form}"

    @property
    def controlled(self) -> bool:
        return self.dea_schedule is not None


class Tenant(Contract):
    tenant_id: str
    name: str
    formulary_id: str


class Catalogue(Contract):
    products: dict[str, Product]
    offers: dict[str, list[Offer]]
    formularies: dict[str, list[str]]
    tenants: list[Tenant]
    source: str
    """``stubs@<digest>`` of the agent stubs the catalogue was built from."""

    def on_formulary(self, tenant: Tenant, sku: str) -> bool:
        return sku in self.formularies.get(tenant.formulary_id, [])

    def tenant(self, tenant_id: str) -> Tenant:
        return next(t for t in self.tenants if t.tenant_id == tenant_id)


_SUPPLIERS = {
    "sup_amerisource": "AmerisourceBergen",
    "sup_cardinal": "Cardinal Health",
    "sup_mckesson": "McKesson",
    "sup_henry": "Henry Schein",
}

# (sku, generic, brand, strength, form, pack, schedule, cold, default formulary?, offers)
_EXTRA: list[
    tuple[
        str,
        str,
        str | None,
        str,
        str,
        int,
        str | None,
        bool,
        bool,
        list[tuple[str, float, int, int, int]],
    ]
] = [
    (
        "SKU-ATOR-20-90",
        "Atorvastatin",
        "Lipitor",
        "20 mg",
        "tablet",
        90,
        None,
        False,
        True,
        [
            ("sup_amerisource", 6.20, 10, 1400, 2),
            ("sup_cardinal", 5.95, 30, 700, 4),
            ("sup_mckesson", 6.05, 12, 0, 2),
        ],
    ),
    (
        "SKU-OMEP-20-30",
        "Omeprazole",
        None,
        "20 mg",
        "capsule",
        30,
        None,
        False,
        True,
        [("sup_mckesson", 3.40, 10, 2000, 2), ("sup_henry", 3.15, 50, 500, 6)],
    ),
    (
        "SKU-ENOX-40-10",
        "Enoxaparin",
        "Lovenox",
        "40 mg/0.4 mL",
        "prefilled syringe",
        10,
        None,
        True,
        True,
        [("sup_cardinal", 61.80, 1, 140, 3), ("sup_mckesson", 59.90, 5, 40, 5)],
    ),
    (
        "SKU-HUMA-40-2",
        "Adalimumab",
        "Humira",
        "40 mg/0.8 mL",
        "pen",
        2,
        None,
        True,
        False,
        [("sup_cardinal", 2890.00, 1, 12, 4), ("sup_amerisource", 2845.50, 1, 6, 6)],
    ),
    (
        "SKU-HYDR-10-100",
        "Hydrocodone/APAP",
        None,
        "10/325 mg",
        "tablet",
        100,
        "II",
        False,
        False,
        [("sup_amerisource", 31.40, 1, 60, 5), ("sup_mckesson", 29.85, 2, 25, 7)],
    ),
    (
        "SKU-ALPR-1-100",
        "Alprazolam",
        "Xanax",
        "1 mg",
        "tablet",
        100,
        "IV",
        False,
        True,
        [("sup_cardinal", 9.75, 1, 300, 3), ("sup_mckesson", 9.40, 4, 180, 4)],
    ),
    (
        "SKU-TRAM-50-100",
        "Tramadol",
        None,
        "50 mg",
        "tablet",
        100,
        "IV",
        False,
        True,
        [("sup_amerisource", 7.90, 2, 500, 2), ("sup_henry", 7.45, 10, 220, 5)],
    ),
    (
        "SKU-VACC-FLU-10",
        "Influenza vaccine",
        "Fluzone",
        "0.5 mL",
        "single-dose vial",
        10,
        None,
        True,
        True,
        [("sup_henry", 182.00, 1, 90, 2), ("sup_cardinal", 176.40, 2, 45, 5)],
    ),
]

_TENANTS = [
    Tenant(tenant_id="t_riverside", name="Riverside Family Clinic", formulary_id="form_default"),
    Tenant(tenant_id="t_northgate", name="Northgate Pharmacy", formulary_id="form_default"),
    Tenant(tenant_id="t_stmarys", name="St. Mary's Hospital", formulary_id="form_acute_care"),
    Tenant(tenant_id="t_lakeside", name="Lakeside Surgical Center", formulary_id="form_acute_care"),
]


@cache
def load() -> Catalogue:
    """The catalogue: the agent's stubs plus the extra products above."""
    stubs = import_agent_module("agents.procurement_assistant.stubs")
    products: dict[str, Product] = {}
    offers: dict[str, list[Offer]] = {}
    for sku, p in stubs._CATALOG.items():
        products[sku] = Product(
            sku=sku,
            generic_name=p.generic_name,
            brand_name=p.brand_name,
            strength=p.strength,
            dosage_form=p.dosage_form,
            pack_size=p.pack_size,
            dea_schedule=p.dea_schedule,
            cold_chain=p.requires_cold_chain,
        )
        offers[sku] = [
            Offer(
                supplier_id=o.supplier_id,
                supplier_name=o.supplier_name,
                unit_price=o.unit_price,
                min_order_qty=o.min_order_qty,
                in_stock_qty=o.in_stock_qty,
                lead_time_days=o.lead_time_days,
            )
            for o in stubs._OFFERS.get(sku, [])
        ]
    formularies = {k: sorted(v) for k, v in stubs._FORMULARIES.items()}
    for sku, generic, brand, strength, form, pack, sched, cold, default, rows in _EXTRA:
        products[sku] = Product(
            sku=sku,
            generic_name=generic,
            brand_name=brand,
            strength=strength,
            dosage_form=form,
            pack_size=pack,
            dea_schedule=sched,
            cold_chain=cold,
        )
        offers[sku] = [
            Offer(
                supplier_id=sid,
                supplier_name=_SUPPLIERS[sid],
                unit_price=price,
                min_order_qty=moq,
                in_stock_qty=stock,
                lead_time_days=lead,
            )
            for sid, price, moq, stock, lead in rows
        ]
        formularies["form_acute_care"] = sorted({*formularies["form_acute_care"], sku})
        if default:
            formularies["form_default"] = sorted({*formularies["form_default"], sku})
    return Catalogue(
        products=products,
        offers=offers,
        formularies=formularies,
        tenants=list(_TENANTS),
        source=f"stubs@{source_digest(STUBS)}",
    )
