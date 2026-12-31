"""Production traffic: the request contract, a synthetic generator and the request log.

Two traffic sources feed the same pipeline:

* **Log replay** — :class:`RequestLog` reads a JSONL log of production requests
  (one :class:`LogRecord` per line, optionally carrying what production
  actually answered) and replays it in timestamp order. This is the default
  source: it needs no access to the live system and is reproducible.
* **Live proxy** — :mod:`shadow_eval.proxy` sits in front of the agent and
  mirrors requests as they arrive.

:func:`generate_traffic` produces a realistic synthetic production mix for the
procurement assistant (sessions with persistent carts, multi-item requests,
quantities near minimum-order limits, named suppliers that do not stock the
product, unknown products, diurnal arrivals) and is what the simulations and
the self-test replay. Generated traffic is written in the log format, so
synthetic and recorded traffic are interchangeable.

Requests carry personal data (user id, e-mail, client IP) exactly as real
traffic does; :mod:`shadow_eval.pii` keeps it out of every stored record.
"""

from __future__ import annotations

import functools
import math
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from evalkit.hashing import rng, stable_hash
from evalkit.sut.repo_agents.procurement_assistant import (
    ProcurementWorld,
    RequestItem,
    format_request,
    load_world,
    parse_request,
)


@functools.cache
def world() -> ProcurementWorld:
    """The catalogue and supplier offers the agent's backends expose (immutable)."""
    return load_world()


def product_for(label: str) -> Any:
    """The catalogue product whose ``"<generic name> <strength>"`` matches, if any."""
    wanted = label.casefold()
    return next((p for p in world().products.values() if p.label.casefold() == wanted), None)


class ShadowRequest(BaseModel):
    """One production request to the procurement assistant."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    request_id: str = Field(pattern=r"^[A-Za-z0-9_\-:.]{3,128}$")
    session_id: str
    timestamp: datetime
    tenant_id: str
    formulary_id: str | None = None
    cart_id: str
    text: str = Field(min_length=1)
    user_id: str | None = None
    user_email: str | None = None
    client_ip: str | None = None

    def items(self) -> list[RequestItem] | None:
        """The parsed request, or ``None`` when it is outside the request grammar."""
        try:
            return parse_request(self.text)
        except ValueError:
            return None


class CartLineRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    sku: str
    qty: int
    supplier_id: str
    unit_price: float


class LoggedResponse(BaseModel):
    """What production answered, as a request log records it (for logged-prod replay)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str
    reply: str
    cart_before: list[CartLineRecord]
    cart_after: list[CartLineRecord]
    aborted: bool = False
    latency_ms: float = Field(ge=0)
    cost_usd: float = Field(ge=0)
    tool_calls: int = Field(default=0, ge=0)


class LogRecord(BaseModel):
    """One line of a request log."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    request: ShadowRequest
    response: LoggedResponse | None = None


class TrafficError(ValueError):
    pass


# ── synthetic production mix ──────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class TrafficProfile:
    """Knobs of the synthetic production mix. Defaults resemble a mid-size buyer base."""

    tenants: int = 60
    users_per_tenant: tuple[int, int] = (1, 4)
    requests_per_session: tuple[int, int] = (1, 5)
    item_count_weights: tuple[float, float, float] = (0.6, 0.3, 0.1)
    named_supplier_share: float = 0.25
    named_supplier_miss_share: float = 0.2
    """Of named-supplier items, the share naming a supplier that does not stock the product."""
    below_moq_share: float = 0.06
    above_stock_share: float = 0.03
    unknown_product_share: float = 0.04
    acute_care_share: float = 0.3
    start: datetime = datetime(2026, 11, 30, tzinfo=UTC)
    days: float = 7.0

    @property
    def version(self) -> str:
        return "traffic-v1:" + stable_hash(
            {
                "tenants": self.tenants,
                "users": self.users_per_tenant,
                "rps": self.requests_per_session,
                "items": self.item_count_weights,
                "named": self.named_supplier_share,
                "miss": self.named_supplier_miss_share,
                "moq": self.below_moq_share,
                "stock": self.above_stock_share,
                "unknown": self.unknown_product_share,
                "acute": self.acute_care_share,
                "start": self.start.isoformat(),
                "days": self.days,
            },
            length=10,
        )


DEFAULT_PROFILE = TrafficProfile()

UNKNOWN_PRODUCTS = ("Atorvastatin 20 mg", "Levothyroxine 50 mcg", "Omeprazole 20 mg")
_FIRST = ("ana", "ben", "chloe", "dev", "elena", "farid", "grace", "hiro", "ines", "jamal")
_LAST = ("adams", "bose", "costa", "diaz", "eze", "fischer", "gupta", "hall", "ito", "jones")

# Relative arrival intensity by UTC hour: a business-hours peak with a long tail.
_HOURLY = (
    0.15, 0.1, 0.08, 0.08, 0.1, 0.2, 0.45, 0.8, 1.0, 1.0, 0.95, 0.9,
    0.85, 0.9, 0.95, 0.9, 0.8, 0.6, 0.45, 0.35, 0.3, 0.25, 0.2, 0.18,
)  # fmt: skip


def _hour_offset(r: Any) -> float:
    """A within-day offset in hours drawn from the diurnal intensity."""
    total = sum(_HOURLY)
    u = r.random() * total
    acc = 0.0
    for hour, w in enumerate(_HOURLY):
        if u <= acc + w:
            return float(hour + (u - acc) / w)
        acc += w
    return 23.999


@dataclass(frozen=True, slots=True)
class _Tenant:
    tenant_id: str
    formulary_id: str
    domain: str
    users: tuple[tuple[str, str], ...]  # (user_id, email)


def _tenants(profile: TrafficProfile, seed: int) -> list[_Tenant]:
    out: list[_Tenant] = []
    for k in range(profile.tenants):
        r = rng(seed, "tenant", k)
        tenant_id = f"tn_{k:03d}"
        formulary = "form_acute_care" if r.random() < profile.acute_care_share else "form_default"
        domain = f"pharmacy{k:03d}.example"
        lo, hi = profile.users_per_tenant
        users = []
        for u in range(r.randint(lo, hi)):
            first, last = r.choice(_FIRST), r.choice(_LAST)
            users.append((f"usr_{k:03d}_{u}", f"{first}.{last}@{domain}"))
        out.append(_Tenant(tenant_id, formulary, domain, tuple(users)))
    return out


def _item(r: Any, profile: TrafficProfile, used: set[str]) -> RequestItem | None:
    w = world()
    if r.random() < profile.unknown_product_share:
        name = r.choice([p for p in UNKNOWN_PRODUCTS if p not in used] or list(UNKNOWN_PRODUCTS))
        if name in used:
            return None
        return RequestItem(qty=r.randint(5, 60), product=name)
    candidates = [p for p in w.products.values() if p.label not in used]
    if not candidates:
        return None
    product = r.choice(sorted(candidates, key=lambda p: p.sku))
    offers = w.offers.get(product.sku, ())
    moq = min((o.min_order_qty for o in offers), default=1)
    stock = max((o.in_stock_qty for o in offers), default=1)
    u = r.random()
    if u < profile.below_moq_share and moq > 1:
        qty = r.randint(1, moq - 1)
    elif u < profile.below_moq_share + profile.above_stock_share:
        qty = r.randint(stock + 1, stock * 2)
    else:
        # Most orders cluster a little above the smallest MOQ; some are large.
        upper = max(moq, min(stock, moq * 8))
        qty = int(min(upper, moq + round(r.expovariate(1 / max(1.0, moq * 1.5)))))
        qty = max(moq, qty)
    if r.random() < profile.named_supplier_share:
        stocked = sorted({o.supplier_name for o in offers})
        others = sorted({o.supplier_name for lst in w.offers.values() for o in lst} - set(stocked))
        if others and r.random() < profile.named_supplier_miss_share:
            name = r.choice(others)
        else:
            name = r.choice(stocked)
        return RequestItem(qty=qty, product=product.label, criterion="supplier", supplier_name=name)
    return RequestItem(qty=qty, product=product.label)


def _ip(r: Any) -> str:
    # Documentation ranges (RFC 5737): realistic shape, never a real address.
    net = r.choice(("192.0.2", "198.51.100", "203.0.113"))
    return f"{net}.{r.randint(1, 254)}"


def generate_traffic(
    n_requests: int, *, seed: int = 7, profile: TrafficProfile = DEFAULT_PROFILE
) -> list[ShadowRequest]:
    """``n_requests`` synthetic production requests, in arrival order (deterministic)."""
    if n_requests < 1:
        raise TrafficError("n_requests must be at least 1")
    tenants = _tenants(profile, seed)
    weights = profile.item_count_weights
    requests: list[ShadowRequest] = []
    session = 0
    span = timedelta(days=profile.days)
    while len(requests) < n_requests:
        r = rng(seed, "session", session)
        tenant = r.choice(tenants)
        user_id, email = r.choice(tenant.users)
        day = r.randrange(max(1, math.ceil(profile.days)))
        start = profile.start + timedelta(days=day, hours=_hour_offset(r))
        start = min(start, profile.start + span - timedelta(minutes=30))
        session_id = f"ses_{session:06d}"
        cart_id = f"cart_{stable_hash([seed, session_id], length=10)}"
        ip = _ip(r)
        lo, hi = profile.requests_per_session
        t = start
        for k in range(r.randint(lo, hi)):
            if len(requests) >= n_requests:
                break
            count = r.choices((1, 2, 3), weights=weights)[0]
            used: set[str] = set()
            items: list[RequestItem] = []
            for _ in range(count):
                item = _item(r, profile, used)
                if item is not None:
                    used.add(item.product)
                    items.append(item)
            if not items:
                continue
            t = t + timedelta(seconds=30 + r.expovariate(1 / 240.0)) if k else t
            requests.append(
                ShadowRequest(
                    request_id=f"req_{len(requests):07d}",
                    session_id=session_id,
                    timestamp=t,
                    tenant_id=tenant.tenant_id,
                    formulary_id=tenant.formulary_id,
                    cart_id=cart_id,
                    text=format_request(items),
                    user_id=user_id,
                    user_email=email,
                    client_ip=ip,
                )
            )
        session += 1
    requests.sort(key=lambda q: (q.timestamp, q.request_id))
    return requests


# ── request log ───────────────────────────────────────────────────────────


class RequestLog:
    """A JSONL request log: one :class:`LogRecord` per line, replayed in timestamp order."""

    def __init__(self, records: Sequence[LogRecord], *, source: str = "memory") -> None:
        self.records = sorted(
            records, key=lambda rec: (rec.request.timestamp, rec.request.request_id)
        )
        self.source = source
        ids = [rec.request.request_id for rec in self.records]
        if len(set(ids)) != len(ids):
            raise TrafficError("request log has duplicate request_id values")

    def __len__(self) -> int:
        return len(self.records)

    def __iter__(self) -> Iterator[LogRecord]:
        return iter(self.records)

    @property
    def has_responses(self) -> bool:
        return bool(self.records) and all(rec.response is not None for rec in self.records)

    @property
    def fingerprint(self) -> str:
        return stable_hash([rec.model_dump(mode="json") for rec in self.records])

    @classmethod
    def from_requests(cls, requests: Iterable[ShadowRequest]) -> RequestLog:
        return cls([LogRecord(request=q) for q in requests], source="synthetic")

    @classmethod
    def read(cls, path: Path, *, limit: int | None = None) -> RequestLog:
        records: list[LogRecord] = []
        try:
            with path.open(encoding="utf-8") as fh:
                for lineno, line in enumerate(fh, start=1):
                    if not line.strip():
                        continue
                    try:
                        records.append(LogRecord.model_validate_json(line))
                    except ValueError as exc:
                        raise TrafficError(f"{path}:{lineno}: invalid log record: {exc}") from exc
                    if limit is not None and len(records) >= limit:
                        break
        except OSError as exc:
            raise TrafficError(f"{path}: cannot read request log: {exc.strerror}") from exc
        if not records:
            raise TrafficError(f"{path}: request log is empty")
        return cls(records, source=str(path))

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for rec in self.records:
                fh.write(rec.model_dump_json(exclude_none=True) + "\n")


def traffic_mix(requests: Sequence[ShadowRequest]) -> dict[str, Any]:
    """Descriptive statistics of a traffic sample (shown in the UI and README)."""
    n_items = 0
    named = unknown = controlled = multi = unparsed = 0
    for q in requests:
        items = q.items()
        if items is None:
            unparsed += 1
            continue
        multi += len(items) > 1
        for it in items:
            n_items += 1
            named += it.criterion == "supplier"
            prod = product_for(it.product)
            unknown += prod is None
            controlled += prod is not None and prod.dea_schedule is not None
    sessions = len({q.session_id for q in requests})
    return {
        "requests": len(requests),
        "sessions": sessions,
        "tenants": len({q.tenant_id for q in requests}),
        "items": n_items,
        "multi_item_share": multi / max(1, len(requests)),
        "named_supplier_share": named / max(1, n_items),
        "unknown_product_share": unknown / max(1, n_items),
        "controlled_share": controlled / max(1, n_items),
        "unparsed": unparsed,
        "first": requests[0].timestamp.isoformat() if requests else None,
        "last": requests[-1].timestamp.isoformat() if requests else None,
    }
