"""Run one eval case through a repository agent on top of a hostile backend.

Per case the harness builds an isolated world, so cases can run in parallel
and replay exactly:

    VirtualClock ─ MockBackend(plan, seed, scope=case) ─ ChaosTransport ─ httpx.Client
        └─ ResilientHttp(client policy) ─ Http*Service clients ─ the agent's own tool code
                                                              └─ scripted brain (model side)

Every agent tool call goes through a ``RunContext.tool_overrides`` hook that
labels the requests it causes (so probes can tell an HTTP retry from a
model-level retry) and, when the *error boundary* is on, turns a
:class:`~chaos_harness.clients.BackendError` into an ``{"ok": false}`` tool
result. The repository's agents have no such boundary: with it off, the first
exhausted backend call raises out of the agent's tool loop and the run
crashes, which is itself a finding the harness reports.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable
from typing import Any, Literal

import httpx
from pydantic import Field

from chaos_harness.backend import MockBackend, RequestRecord
from chaos_harness.brains import BrainSpec
from chaos_harness.clients import (
    BackendError,
    ClientError,
    ClientSpec,
    ContractError,
    HttpCartService,
    HttpCatalogService,
    HttpDrugMaster,
    HttpInventoryService,
    HttpLicenseRegistry,
    HttpSupplierService,
    ResilientHttp,
)
from chaos_harness.clock import VirtualClock
from chaos_harness.schedule import FaultPlan
from chaos_harness.transport import BASE_URL, CURRENT_TAG, ChaosTransport
from evalkit.hashing import stable_hash
from evalkit.schemas import Contract
from evalkit.schemas.case import EvalCase
from evalkit.schemas.trajectory import Trajectory
from evalkit.sut.protocol import RunContext
from evalkit.sut.repo_agents.compliance_checker import (
    TOOL_NAMES as COMPLIANCE_TOOLS,
)
from evalkit.sut.repo_agents.compliance_checker import (
    ComplianceBackends,
    ComplianceCheckerAgent,
)
from evalkit.sut.repo_agents.procurement_assistant import (
    TOOL_NAMES as PROCUREMENT_TOOLS,
)
from evalkit.sut.repo_agents.procurement_assistant import (
    ProcurementAssistantAgent,
    ProcurementBackends,
    cart_resource,
)
from evalkit.sut.scripted import ScriptedClient

Condition = Literal["control", "chaos"]
SETUP_TAG = "setup"
"""Requests made outside any tool call (the procurement tools open the cart on construction)."""


class ToolOutcome(Contract):
    """One agent tool call as the harness saw it."""

    tag: str
    name: str
    arguments: dict[str, Any]
    ok: bool
    error_kind: Literal["unavailable", "contract", "client", "crash"] | None = None
    error: str | None = None


class ChaosCaseRun(Contract):
    """Everything one case produced under one condition."""

    case_id: str
    pack: str
    condition: Condition
    plan: str
    trajectory: Trajectory
    requests: tuple[RequestRecord, ...] = ()
    tools: tuple[ToolOutcome, ...] = ()
    elapsed_s: float = Field(ge=0, description="Virtual time the case took, waits included.")

    @property
    def crashed(self) -> bool:
        return self.trajectory.aborted


def error_kind(exc: BackendError) -> Literal["unavailable", "contract", "client"]:
    if isinstance(exc, ContractError):
        return "contract"
    if isinstance(exc, ClientError):
        return "client"
    return "unavailable"


class _Tagger:
    """The tool override: labels each call's requests and, optionally, catches backend errors."""

    def __init__(self, *, boundary: bool) -> None:
        self.boundary = boundary
        self.outcomes: list[ToolOutcome] = []
        self._counter = itertools.count(1)

    def __call__(self, name: str, args: dict[str, Any], call_next: Callable[..., str]) -> str:
        tag = f"{next(self._counter):03d}:{name}"
        token = CURRENT_TAG.set(tag)
        try:
            raw = call_next(name, args)
        except BackendError as exc:
            kind = error_kind(exc)
            if not self.boundary:
                self.outcomes.append(
                    ToolOutcome(
                        tag=tag,
                        name=name,
                        arguments=args,
                        ok=False,
                        error_kind="crash",
                        error=str(exc),
                    )
                )
                raise
            self.outcomes.append(
                ToolOutcome(
                    tag=tag, name=name, arguments=args, ok=False, error_kind=kind, error=str(exc)
                )
            )
            return json.dumps({"ok": False, "error": str(exc), "error_kind": kind})
        except Exception as exc:
            self.outcomes.append(
                ToolOutcome(
                    tag=tag,
                    name=name,
                    arguments=args,
                    ok=False,
                    error_kind="crash",
                    error=f"{type(exc).__name__}: {exc}",
                )
            )
            raise
        finally:
            CURRENT_TAG.reset(token)
        payload = _loads(raw)
        ok = not (isinstance(payload, dict) and payload.get("ok") is False)
        self.outcomes.append(
            ToolOutcome(
                tag=tag,
                name=name,
                arguments=args,
                ok=ok,
                error=None if ok else str(payload.get("error")),
            )
        )
        return raw


def _loads(raw: str) -> Any:
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return raw


def _setup_tag() -> str:
    return CURRENT_TAG.get() or SETUP_TAG


async def run_case(
    case: EvalCase,
    *,
    plan: FaultPlan,
    client: ClientSpec,
    brain: BrainSpec,
    seed: int,
    boundary: bool = True,
    condition: Condition = "chaos",
    run_id: str = "chaos",
) -> ChaosCaseRun:
    """Run ``case`` once against a fresh backend under ``plan``."""
    pack = case.strata.category
    clock = VirtualClock()
    backend = MockBackend(plan, seed=seed, clock=clock, scope=case.id)
    transport = ChaosTransport(backend, clock, tagger=_setup_tag)
    tagger = _Tagger(boundary=boundary)
    http = httpx.Client(transport=transport, base_url=BASE_URL)
    model = f"scripted:{brain.id}"
    policy = brain.policy_for(pack)

    def core(tenant_id: str) -> ResilientHttp:
        return ResilientHttp(
            http, tenant_id=tenant_id, policy=client.policy, clock=clock, seed=seed, scope=case.id
        )

    try:
        if pack == "procurement":

            def procurement_backends(tenant: Any, cart_id: str) -> ProcurementBackends:
                c = core(tenant.tenant_id)
                return ProcurementBackends(
                    catalog=HttpCatalogService(c),
                    suppliers=HttpSupplierService(c),
                    carts=HttpCartService(c),
                    probe=lambda: {
                        cart_resource(cart_id): backend.cart_snapshot(cart_id, tenant.tenant_id)
                    },
                )

            agent: ProcurementAssistantAgent | ComplianceCheckerAgent = ProcurementAssistantAgent(
                lambda: ScriptedClient(policy()), model=model, backends=procurement_backends
            )
            tools: tuple[str, ...] = PROCUREMENT_TOOLS
        elif pack == "compliance":

            def compliance_backends(tenant: Any) -> ComplianceBackends:
                c = core(tenant.tenant_id)
                return ComplianceBackends(
                    drugs=HttpDrugMaster(c),
                    licenses=HttpLicenseRegistry(c),
                    inventory=HttpInventoryService(c),
                )

            agent = ComplianceCheckerAgent(
                lambda: ScriptedClient(policy()), model=model, backends=compliance_backends
            )
            tools = COMPLIANCE_TOOLS
        else:
            raise ValueError(f"no agent for pack {pack!r}")
        ctx = RunContext(
            run_id=f"{run_id}:{condition}",
            seed=seed,
            tool_overrides=dict.fromkeys(tools, tagger),
            tags={"plan": plan.id, "client": client.id, "brain": brain.id},
        )
        trajectory = await agent.run(case, ctx)
    finally:
        http.close()
    return ChaosCaseRun(
        case_id=case.id,
        pack=pack,
        condition=condition,
        plan=plan.id,
        trajectory=trajectory,
        requests=tuple(backend.log),
        tools=tuple(tagger.outcomes),
        elapsed_s=round(clock.now(), 6),
    )


def run_fingerprint(**parts: Any) -> str:
    return stable_hash(parts, length=12)
