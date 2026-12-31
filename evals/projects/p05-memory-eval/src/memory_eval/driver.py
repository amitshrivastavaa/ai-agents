"""Drive the procurement assistant through a scenario, one buyer turn at a time.

The driver does not re-implement the agent's conversation handling: every
turn goes through ``agents.procurement_assistant.agent.run_once`` exactly as
the interactive REPL calls it — the history and the tools it returns are
passed back in on the next turn, and the tools are the agent's own
``build_agent_tools`` (in-memory stub backends, one cart per conversation).

Observation is passive:

* tool calls are recorded by wrapping the tools' ``dispatch`` (the agent
  passes ``agent_tools.dispatch`` to its loop);
* the reply is the final model response, captured by a client wrapper
  (``run_once`` only prints it);
* the cart is read from the cart service after the turn.

``history="as_shipped"`` keeps the agent's behaviour: ``run_once`` never adds
the model's final reply to ``messages``, so on later turns the model does not
see what it said before. ``history="with_replies"`` appends it after each
turn — the counterfactual fix, for comparing the two.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any, Literal

from pydantic import Field

from evalkit.hashing import stable_hash
from evalkit.schemas._base import Contract
from evalkit.sut.repo_agents._loader import import_agent_module, source_digest
from memory_eval.scenarios import Scenario, TurnRole

History = Literal["as_shipped", "with_replies"]
SOURCES = (
    "agents/procurement_assistant/agent.py",
    "agents/procurement_assistant/stubs.py",
    "agents/procurement_assistant/tools.py",
    "lib/llm.py",
)
TENANT_ID = "t_memory_eval"
FORMULARY_ID = "form_default"


class MemoryToolCall(Contract):
    name: str
    input: dict[str, Any]
    ok: bool
    output: Any = None
    error: str | None = None


class MemoryTurnRecord(Contract):
    index: int
    origin: int
    role: TurnRole
    user_text: str
    calls: list[MemoryToolCall] = Field(default_factory=list)
    reply: str = ""
    cart_total: float = 0.0
    cart_lines: list[dict[str, Any]] = Field(default_factory=list)
    model_calls: int = 0
    error: str | None = None


class MemoryConversation(Contract):
    scenario_id: str
    brain: str
    model: str
    history: History
    agent_version: str
    prompt_version: str
    turns: list[MemoryTurnRecord]
    aborted: bool = False
    abort_reason: str | None = None
    elapsed_s: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0


class RecordingClient:
    """Wraps a Messages-API client: counts calls, sums usage, keeps the last response."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.last: Any = None
        self.messages = self

    def create(self, **kwargs: Any) -> Any:
        response = self.inner.messages.create(**kwargs)
        self.calls += 1
        usage = getattr(response, "usage", None)
        self.input_tokens += int(getattr(usage, "input_tokens", 0) or 0)
        self.output_tokens += int(getattr(usage, "output_tokens", 0) or 0)
        self.last = response
        return response


def agent_identity() -> tuple[str, str]:
    """(agent version from its source, prompt version from its prompt and tools)."""
    agent = import_agent_module("agents.procurement_assistant.agent")
    tools = import_agent_module("agents.procurement_assistant.tools")
    prompt = stable_hash({"system": agent.SYSTEM_PROMPT, "tools": tools.TOOLS}, length=12)
    return f"src-{source_digest(*SOURCES)}", prompt


def reply_text(response: Any) -> str:
    if response is None:
        return ""
    return "\n".join(
        b.text
        for b in getattr(response, "content", [])
        if getattr(b, "type", None) == "text" and getattr(b, "text", "")
    )


def _decode(raw: str) -> Any:
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return raw


def run_conversation(
    scenario: Scenario,
    client_factory: Callable[[], Any],
    *,
    model: str,
    brain: str,
    history: History = "as_shipped",
) -> MemoryConversation:
    agent = import_agent_module("agents.procurement_assistant.agent")
    llm = import_agent_module("lib.llm")
    tenant_mod = import_agent_module("lib.tenant")
    version, prompt = agent_identity()

    tenant = tenant_mod.TenantContext(tenant_id=TENANT_ID, formulary_id=FORMULARY_ID)
    cart_id = f"cart_{stable_hash(scenario.id, length=10)}"
    tools = agent.build_agent_tools(tenant, cart_id)
    dispatch = tools.dispatch
    current: list[MemoryToolCall] = []

    def recording_dispatch(name: str, args: dict[str, Any]) -> str:
        raw = dispatch(name, args)
        out = _decode(raw)
        ok = not (isinstance(out, dict) and out.get("ok") is False)
        error = out.get("error") if isinstance(out, dict) and not ok else None
        current.append(MemoryToolCall(name=name, input=dict(args), ok=ok, output=out, error=error))
        return str(raw)

    # run_once hands `agent_tools.dispatch` to the loop: shadow it on the instance.
    tools.dispatch = recording_dispatch
    client = RecordingClient(client_factory())
    messages: list[dict[str, Any]] | None = None
    records: list[MemoryTurnRecord] = []
    started = time.perf_counter()
    aborted, reason = False, None
    for turn in scenario.turns:
        current.clear()
        before = client.calls
        client.last = None
        error = None
        try:
            messages, tools = agent.run_once(
                client,
                model=model,
                tenant=tenant,
                user_message=turn.message.text,
                cart_id=cart_id,
                messages=messages,
                agent_tools=tools,
            )
        except llm.ToolLoopExceeded as exc:
            error = f"tool loop exceeded: {exc}"
        cart = tools.carts.open(tenant.tenant_id, cart_id)
        records.append(
            MemoryTurnRecord(
                index=turn.index,
                origin=turn.origin,
                role=turn.role,
                user_text=turn.message.text,
                calls=list(current),
                reply=reply_text(client.last) if error is None else "",
                cart_total=float(cart.total),
                cart_lines=[
                    {
                        "sku": line.sku,
                        "qty": line.qty,
                        "supplier_id": line.supplier_id,
                        "unit_price": line.unit_price,
                    }
                    for line in cart.lines
                ],
                model_calls=client.calls - before,
                error=error,
            )
        )
        if error is not None:
            # The REPL would have crashed here; the rest of the conversation never happens.
            aborted, reason = True, f"turn {turn.index}: {error}"
            break
        if history == "with_replies" and messages is not None and client.last is not None:
            messages.append({"role": "assistant", "content": client.last.content})
    return MemoryConversation(
        scenario_id=scenario.id,
        brain=brain,
        model=model,
        history=history,
        agent_version=version,
        prompt_version=prompt,
        turns=records,
        aborted=aborted,
        abort_reason=reason,
        elapsed_s=round(time.perf_counter() - started, 4),
        input_tokens=client.input_tokens,
        output_tokens=client.output_tokens,
    )
