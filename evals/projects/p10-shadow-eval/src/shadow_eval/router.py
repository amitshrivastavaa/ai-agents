"""Deterministic, sticky traffic splitting.

Each request maps to a *unit* (by default its session; optionally its user,
tenant or the request itself). The unit is hashed with an experiment salt
into one of 10,000 buckets, and the unit is shadowed when its bucket is below
``rate × 10,000``. Consequences, all tested:

* **Deterministic** — no state, no randomness at request time; any service
  replica routes a request identically.
* **Sticky** — every request of a unit gets the same decision, so a shadowed
  session is shadowed end to end and its cart history is coherent.
* **Monotone** — raising the rate only adds units: everything shadowed at 5%
  is still shadowed at 10%, so ramping up never reshuffles the sample.
* **Independent across experiments** — a different salt gives an
  independent split, so consecutive experiments do not reuse the same users.

Session-level stickiness is what an online agent experiment wants: the agent
is stateful across a session (the cart), so mixing arms within a session
would compare trajectories that started from different states.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from evalkit.stats.intervals import wilson_interval
from shadow_eval.traffic import ShadowRequest

BUCKETS = 10_000
Unit = Literal["session", "user", "tenant", "request"]


class RouterConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    rate: float = Field(default=0.05, gt=0.0, le=1.0)
    salt: str = Field(default="shadow-1", min_length=1, max_length=64)
    unit: Unit = "session"


class TrafficRouter:
    def __init__(self, config: RouterConfig | None = None) -> None:
        self.config = config or RouterConfig()
        self._threshold = round(self.config.rate * BUCKETS)

    def unit_of(self, request: ShadowRequest) -> str:
        unit = self.config.unit
        if unit == "session":
            return request.session_id
        if unit == "user":
            return request.user_id or request.session_id
        if unit == "tenant":
            return request.tenant_id
        return request.request_id

    def bucket(self, unit_id: str) -> int:
        digest = hashlib.sha256(f"{self.config.salt}:{unit_id}".encode()).digest()
        return int.from_bytes(digest[:8], "big") % BUCKETS

    def routes(self, request: ShadowRequest) -> bool:
        return self.bucket(self.unit_of(request)) < self._threshold


class RoutingReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    rate: float
    salt: str
    unit: Unit
    requests: int
    shadowed_requests: int
    units: int
    shadowed_units: int
    unit_share: float
    unit_share_lower: float
    unit_share_upper: float
    sticky_violations: int
    """Units whose requests were routed inconsistently. Always 0 for this router."""


def routing_report(router: TrafficRouter, requests: Sequence[ShadowRequest]) -> RoutingReport:
    decisions: dict[str, set[bool]] = {}
    shadowed = 0
    for q in requests:
        routed = router.routes(q)
        shadowed += routed
        decisions.setdefault(router.unit_of(q), set()).add(routed)
    per_unit = Counter(True in d for d in decisions.values())
    units = len(decisions)
    share = wilson_interval(per_unit[True], units) if units else None
    return RoutingReport(
        rate=router.config.rate,
        salt=router.config.salt,
        unit=router.config.unit,
        requests=len(requests),
        shadowed_requests=shadowed,
        units=units,
        shadowed_units=per_unit[True],
        unit_share=share.value if share else 0.0,
        unit_share_lower=share.lower if share else 0.0,
        unit_share_upper=share.upper if share else 1.0,
        sticky_violations=sum(len(d) > 1 for d in decisions.values()),
    )
