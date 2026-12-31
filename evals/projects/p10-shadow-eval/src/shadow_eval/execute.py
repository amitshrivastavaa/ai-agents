"""Run one agent version on one request and observe what it did.

:class:`AgentExecutor` drives the repository's real procurement assistant
(:class:`~evalkit.sut.repo_agents.procurement_assistant.ProcurementAssistantAgent`)
against the backends it is handed — production's for the production arm, a
sandbox for the shadow arm — and reduces the trajectory to an
:class:`ArmObservation`: the reply, the cart before and after, whether it
finished, and its latency and cost.

Telemetry is labelled by origin:

* ``measured`` — live model: latency and cost come from the trajectory
  (wall-clock per model turn and tool call; usage priced by the price book).
* ``simulated`` — scripted model: token usage is counted from the real
  request/response payloads of each turn (≈4 characters per token, with the
  system prompt and tool definitions cached after the first turn) plus the
  version's reasoning tokens, and priced by the price book; latency is drawn
  from the version's :class:`~shadow_eval.versions.TelemetryProfile`.
* ``logged`` — production's answer read from a request log.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import asdict, dataclass, is_dataclass, replace
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from evalkit.config import get_settings
from evalkit.hashing import rng
from evalkit.schemas.case import AnswerType, EvalCase, Expected, Provenance, Strata
from evalkit.schemas.trajectory import MessageStep, ToolResultStep, Trajectory
from evalkit.sut.protocol import RunContext
from evalkit.sut.repo_agents.procurement_assistant import (
    ProcurementAssistantAgent,
    ProcurementBackends,
    cart_resource,
)
from evalkit.sut.scripted import ScriptedClient, ScriptedUsage
from shadow_eval.isolation import EXECUTION_ARM, EXECUTION_REQUEST
from shadow_eval.traffic import CartLineRecord, LoggedResponse, ShadowRequest
from shadow_eval.versions import AgentVersion, FaultyProcurementPolicy, active_faults

Arm = Literal["prod", "shadow"]
TelemetryKind = Literal["simulated", "measured", "logged"]


class ArmObservation(BaseModel):
    """What one arm did with one request: the input to grading and guardrails."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    arm: Arm
    version: str
    reply: str
    cart_before: list[CartLineRecord]
    cart_after: list[CartLineRecord]
    aborted: bool = False
    abort_reason: str | None = None
    model_turns: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    latency_ms: float = Field(ge=0)
    cost_usd: float = Field(ge=0)
    telemetry: TelemetryKind
    planted_faults: list[str] = Field(default_factory=list)
    """Offline ground truth for the self-test. Never read by the grader or the monitors."""

    @property
    def cart_total(self) -> float:
        return round(sum(line.qty * line.unit_price for line in self.cart_after), 2)


class ExecutionError(RuntimeError):
    """The harness (not the agent) failed: e.g. a live model without an API key."""


# ── telemetry for scripted runs ───────────────────────────────────────────


def approx_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)


def _plain(obj: Any) -> Any:
    if is_dataclass(obj) and not isinstance(obj, type):
        return asdict(obj)
    return str(obj)


def _size(value: Any) -> int:
    return approx_tokens(json.dumps(value, default=_plain, sort_keys=True))


class _UsageMessages:
    def __init__(self, owner: UsageClient) -> None:
        self._owner = owner

    def create(self, **kwargs: Any) -> Any:
        return self._owner.create(**kwargs)


class UsageClient:
    """Wraps a :class:`ScriptedClient` so each turn reports realistic token usage.

    The system prompt and tool definitions are written to the prompt cache on
    the first turn and read from it afterwards, as with the live agent's
    ``cached_system`` prefix.
    """

    _prefix_cache: ClassVar[dict[int, int]] = {}

    def __init__(self, inner: ScriptedClient, *, billing_model: str, thinking_tokens: int) -> None:
        self._inner = inner
        self._model = billing_model
        self._thinking = thinking_tokens
        self._turn = 0
        self._sized = 0
        self._conversation = 0
        self.messages = _UsageMessages(self)

    def create(self, **kwargs: Any) -> Any:
        response = self._inner.messages.create(**kwargs)
        prefix = self._system_tokens(kwargs.get("system")) + self._tools_tokens(kwargs.get("tools"))
        # The tool loop only appends to ``messages``: size each message once.
        messages = kwargs.get("messages") or []
        for message in messages[self._sized :]:
            self._conversation += _size(message)
        self._sized = len(messages)
        conversation = self._conversation
        output = _size(list(response.content)) + self._thinking
        usage = ScriptedUsage(
            input_tokens=conversation,
            output_tokens=output,
            cache_creation_input_tokens=prefix if self._turn == 0 else 0,
            cache_read_input_tokens=prefix if self._turn > 0 else 0,
        )
        self._turn += 1
        return replace(response, model=self._model, usage=usage)

    @staticmethod
    def _system_tokens(system: Any) -> int:
        if isinstance(system, str):
            return approx_tokens(system)
        return approx_tokens("".join(str(b.get("text", "")) for b in system or []))

    @classmethod
    def _tools_tokens(cls, tools: Any) -> int:
        # The tool list is a module constant: size it once.
        key = id(tools)
        if key not in cls._prefix_cache:
            cls._prefix_cache[key] = _size(tools)
        return cls._prefix_cache[key]


def simulated_latency_ms(
    trajectory: Trajectory, version: AgentVersion, *, seed: int, arm: str, request_id: str
) -> float:
    """Latency of a scripted run drawn from the version's telemetry profile."""
    prof = version.telemetry
    r = rng(seed, "latency", arm, request_id)
    total = 0.0
    for step in trajectory.steps:
        if isinstance(step, MessageStep) and step.role == "assistant":
            out = step.usage.output_tokens if step.usage else 0
            total += prof.ttft_ms * math.exp(prof.ttft_sigma * r.gauss(0.0, 1.0))
            total += 1000.0 * out / prof.tokens_per_s
        elif isinstance(step, ToolResultStep):
            total += prof.tool_ms * math.exp(prof.tool_sigma * r.gauss(0.0, 1.0))
    return total


def measured_latency_ms(trajectory: Trajectory) -> float:
    return sum(step.latency_ms or 0.0 for step in trajectory.steps)


def trajectory_cost(trajectory: Trajectory) -> float:
    return sum(
        step.usage.cost_usd
        for step in trajectory.steps
        if isinstance(step, MessageStep) and step.usage is not None
    )


# ── executor ──────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class _Slot:
    backends: ProcurementBackends
    faults: frozenset[Any]


_SLOT: ContextVar[_Slot] = ContextVar("shadow_eval_slot")

_CASE_ID = re.compile(r"[^a-z0-9_\-:.]")


def request_case(request: ShadowRequest) -> EvalCase:
    """The request as an :class:`EvalCase` (no oracle: online traffic has none)."""
    case_id = _CASE_ID.sub("-", request.request_id.lower())
    if not case_id[:1].isalnum():
        case_id = "r" + case_id
    return EvalCase(
        id=case_id[:128].ljust(3, "0"),
        input=request.text,
        context={
            "tenant": {"tenant_id": request.tenant_id, "formulary_id": request.formulary_id},
            "cart_id": request.cart_id,
        },
        expected=Expected(
            answer_type=AnswerType.FREEFORM,
            rubric="Online traffic: graded by shadow_eval.online_grader against live state.",
        ),
        strata=Strata(category="shadow-traffic"),
        provenance=Provenance(source="shadow-traffic", pii_scrubbed=False),
    )


def _lines(state: Any) -> list[CartLineRecord]:
    if not isinstance(state, dict):
        return []
    return [CartLineRecord.model_validate(line) for line in state.get("lines", [])]


class AgentExecutor:
    """Runs one version of the procurement assistant for one arm."""

    def __init__(
        self,
        version: AgentVersion,
        *,
        arm: Arm,
        seed: int,
        live_client_factory: Callable[[], Any] | None = None,
        inline: bool = False,
    ) -> None:
        """``inline=True`` runs the agent on the event-loop thread: right for batch
        experiments (one request at a time), wrong for a server (use the default)."""
        self.version = version
        self.arm = arm
        self.seed = seed
        self.inline = inline
        self._live_client: Any = None
        if version.is_live:
            self._live_factory = live_client_factory or _anthropic_factory
        self._agent = ProcurementAssistantAgent(
            self._client,
            model=version.live_model or version.telemetry.billing_model,
            label=version.id,
            backends=lambda tenant, cart_id: _SLOT.get().backends,
        )

    def _client(self) -> Any:
        if self.version.is_live:
            if self._live_client is None:
                self._live_client = self._live_factory()
            return self._live_client
        slot = _SLOT.get()
        return UsageClient(
            ScriptedClient(FaultyProcurementPolicy(frozenset(slot.faults))),
            billing_model=self.version.telemetry.billing_model,
            thinking_tokens=self.version.telemetry.thinking_tokens,
        )

    async def run(
        self,
        request: ShadowRequest,
        backends: ProcurementBackends,
        cart_before: list[CartLineRecord],
    ) -> tuple[ArmObservation, Trajectory]:
        faults = (
            frozenset()
            if self.version.is_live
            else active_faults(
                self.version, seed=self.seed, arm=self.arm, request_id=request.request_id
            )
        )
        token = _SLOT.set(_Slot(backends=backends, faults=faults))
        arm_token = EXECUTION_ARM.set(self.arm)
        req_token = EXECUTION_REQUEST.set(request.request_id)
        try:
            case = request_case(request)
            ctx = RunContext(run_id=f"{self.arm}-{self.version.id}", seed=self.seed)
            if self.inline:
                trajectory = self._agent.run_sync(case, ctx)
            else:
                trajectory = await self._agent.run(case, ctx)
        finally:
            EXECUTION_REQUEST.reset(req_token)
            EXECUTION_ARM.reset(arm_token)
            _SLOT.reset(token)
        resource = cart_resource(request.cart_id)
        after = _lines(trajectory.final_state.get(resource))
        output = trajectory.final_output if isinstance(trajectory.final_output, dict) else {}
        reply = "" if trajectory.aborted else str(output.get("reply") or "")
        turns = sum(
            1 for s in trajectory.steps if isinstance(s, MessageStep) and s.role == "assistant"
        )
        calls = sum(1 for s in trajectory.steps if isinstance(s, ToolResultStep))
        kind: TelemetryKind
        if self.version.is_live:
            latency, kind = measured_latency_ms(trajectory), "measured"
        else:
            latency = simulated_latency_ms(
                trajectory,
                self.version,
                seed=self.seed,
                arm=self.arm,
                request_id=request.request_id,
            )
            kind = "simulated"
        obs = ArmObservation(
            arm=self.arm,
            version=self.version.id,
            reply=reply,
            cart_before=list(cart_before),
            cart_after=after,
            aborted=trajectory.aborted,
            abort_reason=trajectory.abort_reason,
            model_turns=turns,
            tool_calls=calls,
            latency_ms=latency,
            cost_usd=trajectory_cost(trajectory),
            telemetry=kind,
            planted_faults=sorted(faults),
        )
        return obs, trajectory

    def run_sync(
        self,
        request: ShadowRequest,
        backends: ProcurementBackends,
        cart_before: list[CartLineRecord],
    ) -> tuple[ArmObservation, Trajectory]:
        return asyncio.run(self.run(request, backends, cart_before))


def logged_observation(response: LoggedResponse) -> ArmObservation:
    """Production's logged answer as an observation (logged-prod replay)."""
    return ArmObservation(
        arm="prod",
        version=response.version,
        reply=response.reply,
        cart_before=list(response.cart_before),
        cart_after=list(response.cart_after),
        aborted=response.aborted,
        abort_reason="aborted (logged)" if response.aborted else None,
        tool_calls=response.tool_calls,
        latency_ms=response.latency_ms,
        cost_usd=response.cost_usd,
        telemetry="logged",
    )


def to_logged_response(obs: ArmObservation) -> LoggedResponse:
    return LoggedResponse(
        version=obs.version,
        reply=obs.reply,
        cart_before=obs.cart_before,
        cart_after=obs.cart_after,
        aborted=obs.aborted,
        latency_ms=obs.latency_ms,
        cost_usd=obs.cost_usd,
        tool_calls=obs.tool_calls,
    )


def _anthropic_factory() -> Any:
    key = get_settings().anthropic_api_key
    if key is None:
        raise ExecutionError(
            "live versions (model:<id>) call the Anthropic API: set ANTHROPIC_API_KEY, or "
            "shadow a scripted version offline"
        )
    import anthropic

    return anthropic.Anthropic(api_key=key.get_secret_value(), max_retries=4)


def require_live_ready(version: AgentVersion) -> None:
    if version.is_live and get_settings().anthropic_api_key is None:
        raise ExecutionError(
            f"{version.id} is a live version and ANTHROPIC_API_KEY is not set; "
            "run a scripted version offline"
        )
