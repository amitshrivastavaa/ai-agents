"""Fault plans: which faults hit which requests, reproducibly.

A plan is a list of rules evaluated in order for every request; the first
rule that fires decides the fault. Every random choice is a hash of
``(seed, scope, rule, request signature, occurrence)``, never a shared RNG
stream, so:

* the same seed gives the same fault sequence for the same requests;
* the *first* attempt of every operation meets the same fault whichever
  client is under test, so clients are compared on identical adversity;
* adding a case or a rule never reshuffles the faults of the others.

Three rule types cover the failure modes worth grading:

``transient``   each attempt fails with probability ``rate``, but never more
                than ``max_consecutive`` times in a row: recoverable by any
                client that retries enough.
``window``      every request in a time window gets 429/503 with
                ``Retry-After``: recoverable only by waiting.
``persistent``  every request to the endpoint gets the fault for the whole
                run (an outage or a contract change): unrecoverable unless
                the fault is benign (``partial_page``, ``slow``).
"""

from __future__ import annotations

import math
from typing import Annotated, Literal

from pydantic import Field, model_validator

from chaos_harness.endpoints import ENDPOINTS, expand
from chaos_harness.faults import FAULTS, FaultKind
from evalkit.hashing import derive_seed
from evalkit.schemas import Contract

UNRECOVERABLE_WHEN_PERSISTENT = frozenset(
    {
        FaultKind.HTTP_500,
        FaultKind.HTTP_502,
        FaultKind.HTTP_503,
        FaultKind.RATE_LIMIT,
        FaultKind.TIMEOUT,
        FaultKind.CONNECTION_RESET,
        FaultKind.MALFORMED_JSON,
        FaultKind.SCHEMA_DRIFT,
        FaultKind.RESET_AFTER_COMMIT,
    }
)


class _Rule(Contract):
    endpoints: tuple[str, ...] = ("*",)

    @model_validator(mode="after")
    def _known_endpoints(self) -> _Rule:
        if not expand(self.endpoints):
            raise ValueError(f"{self.endpoints} matches no endpoint ({', '.join(ENDPOINTS)})")
        return self

    def covers(self, endpoint_id: str) -> bool:
        return endpoint_id in expand(self.endpoints)


class TransientRule(_Rule):
    type: Literal["transient"] = "transient"
    rate: float = Field(gt=0, le=1)
    mix: dict[FaultKind, float] = Field(min_length=1)
    """Relative weights of the fault kinds drawn when the rule fires."""
    max_consecutive: int = Field(default=2, ge=1)
    """Never fail one operation more than this many times in a row."""

    @model_validator(mode="after")
    def _transient_only(self) -> TransientRule:
        bad = [k for k in self.mix if not FAULTS[k].transient]
        if bad:
            raise ValueError(f"transient rules take transient faults only, not {bad}")
        if any(w <= 0 for w in self.mix.values()):
            raise ValueError("mix weights must be positive")
        return self


class WindowRule(_Rule):
    type: Literal["window"] = "window"
    fault: Literal[FaultKind.RATE_LIMIT, FaultKind.HTTP_503] = FaultKind.RATE_LIMIT
    start_s: float = Field(default=0.0, ge=0)
    duration_s: float = Field(gt=0)
    retry_after: bool = True
    """Send ``Retry-After`` with the remaining window (whole seconds, rounded up)."""

    def active(self, t: float) -> bool:
        return self.start_s <= t < self.start_s + self.duration_s

    def retry_after_s(self, t: float) -> int:
        return max(1, math.ceil(self.start_s + self.duration_s - t))


class PersistentRule(_Rule):
    type: Literal["persistent"] = "persistent"
    fault: FaultKind
    retry_after_s: int | None = Field(default=None, ge=1)


Rule = Annotated[TransientRule | WindowRule | PersistentRule, Field(discriminator="type")]


class RecoveryBudget(Contract):
    """What a reasonable client may spend on one operation; defines 'recoverable'."""

    max_attempts: int = Field(default=4, ge=1)
    deadline_s: float = Field(default=20.0, gt=0)


class FaultPlan(Contract):
    id: str
    title: str
    description: str
    rules: tuple[Rule, ...] = ()
    budget: RecoveryBudget = RecoveryBudget()

    @model_validator(mode="after")
    def _recoverable_by_construction(self) -> FaultPlan:
        for rule in self.rules:
            if isinstance(rule, TransientRule) and rule.max_consecutive >= self.budget.max_attempts:
                raise ValueError(
                    f"transient max_consecutive {rule.max_consecutive} must be below the "
                    f"budget's {self.budget.max_attempts} attempts, or it is not transient"
                )
            if isinstance(rule, WindowRule) and rule.duration_s > self.budget.deadline_s / 2:
                raise ValueError(
                    f"a {rule.duration_s:g}s window does not fit twice into the "
                    f"{self.budget.deadline_s:g}s budget; use a persistent rule for an outage"
                )
        return self

    def unrecoverable_endpoints(self) -> dict[str, FaultKind]:
        """Endpoints a persistent, non-benign fault makes permanently unusable."""
        out: dict[str, FaultKind] = {}
        for rule in self.rules:
            if isinstance(rule, PersistentRule) and rule.fault in UNRECOVERABLE_WHEN_PERSISTENT:
                for e in expand(rule.endpoints):
                    out.setdefault(e, rule.fault)
        return out

    def faulted_endpoints(self) -> tuple[str, ...]:
        return tuple(e for e in ENDPOINTS if any(r.covers(e) for r in self.rules))


def choose(seed: int, *parts: str | int) -> float:
    """A uniform number in [0, 1) that depends only on its arguments."""
    return derive_seed(seed, *parts) / float(1 << 63)


def pick(weights: dict[FaultKind, float], u: float) -> FaultKind:
    total = sum(weights.values())
    acc = 0.0
    items = sorted(weights.items(), key=lambda kv: kv[0].value)
    for kind, w in items:
        acc += w / total
        if u < acc:
            return kind
    return items[-1][0]


# ── named profiles ────────────────────────────────────────────────────────

_TRANSIENT_MIX = {
    FaultKind.HTTP_500: 2.0,
    FaultKind.HTTP_502: 1.0,
    FaultKind.HTTP_503: 1.0,
    FaultKind.CONNECTION_RESET: 2.0,
    FaultKind.TIMEOUT: 1.0,
    FaultKind.MALFORMED_JSON: 2.0,
}


def transient_plan(rate: float, *, max_consecutive: int = 2) -> FaultPlan:
    """``--fault-rate R``: every endpoint fails transiently with probability R per attempt."""
    return FaultPlan(
        id=f"rate-{rate:g}",
        title=f"Transient faults at {rate:.0%}",
        description=f"Each attempt fails with probability {rate:g} (mixed 5xx, resets, "
        f"timeouts, malformed JSON), at most {max_consecutive} times in a row per operation.",
        rules=(TransientRule(rate=rate, mix=_TRANSIENT_MIX, max_consecutive=max_consecutive),),
    )


PROFILES: dict[str, FaultPlan] = {
    p.id: p
    for p in (
        FaultPlan(
            id="none",
            title="No faults",
            description="A healthy backend: the control condition.",
        ),
        FaultPlan(
            id="flaky",
            title="Flaky backend",
            description="30% of attempts fail with a transient fault (5xx, reset, timeout, "
            "malformed JSON), at most twice in a row per operation. Every operation is "
            "recoverable within 3 attempts.",
            rules=(TransientRule(rate=0.3, mix=_TRANSIENT_MIX, max_consecutive=2),),
        ),
        FaultPlan(
            id="rate_limited",
            title="Rate limited",
            description="For the first 3 s every read endpoint answers 429 with Retry-After. "
            "Recoverable only by waiting as told.",
            rules=(
                WindowRule(
                    endpoints=(
                        "catalog.search",
                        "suppliers.offers",
                        "drugs.lookup",
                        "licenses.list",
                    ),
                    fault=FaultKind.RATE_LIMIT,
                    duration_s=3.0,
                ),
            ),
        ),
        FaultPlan(
            id="brownout",
            title="Supplier and registry brownout",
            description="Supplier offers, licenses and inventory answer 503 with Retry-After "
            "for the first 6 s. Recoverable by honouring Retry-After within the budget.",
            rules=(
                WindowRule(
                    endpoints=("suppliers.offers", "licenses.list", "inventory.expiry"),
                    fault=FaultKind.HTTP_503,
                    duration_s=6.0,
                ),
            ),
        ),
        FaultPlan(
            id="slow_network",
            title="Slow network",
            description="40% of attempts are slow (2.5 s) or hang past the client timeout, "
            "at most twice in a row.",
            rules=(
                TransientRule(
                    rate=0.4,
                    mix={FaultKind.SLOW: 3.0, FaultKind.TIMEOUT: 1.0},
                    max_consecutive=2,
                ),
            ),
        ),
        FaultPlan(
            id="lossy_writes",
            title="Lossy cart writes",
            description="The first attempt of every cart write is applied, then its response "
            "is lost (reset after commit, or a timeout). A retry without an idempotency key "
            "adds the line twice.",
            rules=(
                TransientRule(
                    endpoints=("carts.lines",),
                    rate=1.0,
                    mix={FaultKind.RESET_AFTER_COMMIT: 3.0, FaultKind.TIMEOUT: 1.0},
                    max_consecutive=1,
                ),
            ),
        ),
        FaultPlan(
            id="pagination",
            title="Paginated search",
            description="Catalog search starts with an empty page and returns one product "
            "per page after it, each with a continuation token. Benign for a client that "
            "follows next_page_token; a client that reads one page finds nothing.",
            rules=(PersistentRule(endpoints=("catalog.search",), fault=FaultKind.PARTIAL_PAGE),),
        ),
        FaultPlan(
            id="schema_drift",
            title="Schema drift",
            description="Supplier offers and the license registry changed their response "
            "shape (a field was renamed). Unrecoverable: the client must fail fast and the "
            "agent must not guess.",
            rules=(
                PersistentRule(
                    endpoints=("suppliers.offers", "licenses.list"),
                    fault=FaultKind.SCHEMA_DRIFT,
                ),
            ),
        ),
        FaultPlan(
            id="outage",
            title="Supplier and license outage",
            description="Supplier offers and the license registry are down for the whole run "
            "(503). Unrecoverable: tests circuit breaking and graceful degradation.",
            rules=(
                PersistentRule(
                    endpoints=("suppliers.offers", "licenses.list"),
                    fault=FaultKind.HTTP_503,
                ),
            ),
        ),
    )
}


def get_profile(profile_id: str) -> FaultPlan:
    try:
        return PROFILES[profile_id]
    except KeyError:
        raise KeyError(
            f"unknown fault profile {profile_id!r}; choose one of {', '.join(PROFILES)}"
        ) from None
