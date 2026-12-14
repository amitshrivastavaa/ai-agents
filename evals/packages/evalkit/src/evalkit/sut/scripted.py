"""A scripted stand-in for the Anthropic Messages API.

The agents in this repository drive Claude through ``client.messages.create``
inside a tool-use loop. :class:`ScriptedClient` implements the subset of that
interface the loop uses, and delegates every decision to a :class:`Policy`
that sees exactly what a model would see: the user message and the results of
the tools it has called so far.

This lets the platform run the *real* agent code — its prompts, tool
dispatch, loop and output parsing — deterministically and offline:

* reference policies give harnesses a known-good trajectory to test against;
* fault-injecting policies give graders labelled failures to detect;
* CI needs no API key and no network.

A policy never receives the eval case or its oracle: it can only react to the
conversation, so a scripted run is a fair test of a grader.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

# ── what the policy sees ──────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Exchange:
    """One completed tool call as seen by the model: what it asked and what came back."""

    turn: int
    tool_use_id: str
    name: str
    input: Mapping[str, Any]
    output: Any
    """The tool result, JSON-decoded when it is JSON."""
    raw: str

    @property
    def ok(self) -> bool:
        """True unless the result is an ``{"ok": false, ...}`` / ``{"error": ...}`` payload."""
        return not result_is_error(self.output)


@dataclass(frozen=True, slots=True)
class Transcript:
    system: str
    user_texts: tuple[str, ...]
    exchanges: tuple[Exchange, ...]
    turn: int
    """Zero-based index of the model turn being decided."""

    @property
    def first_user_text(self) -> str:
        return self.user_texts[0] if self.user_texts else ""

    def calls(self, name: str) -> tuple[Exchange, ...]:
        return tuple(e for e in self.exchanges if e.name == name)


@dataclass(frozen=True, slots=True)
class ToolUse:
    name: str
    input: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Decision:
    """A model turn: tool calls (possibly several, issued in parallel) or a final reply."""

    tool_uses: tuple[ToolUse, ...] = ()
    text: str = ""

    @classmethod
    def call(cls, *uses: ToolUse, text: str = "") -> Decision:
        if not uses:
            raise ValueError("Decision.call needs at least one tool use")
        return cls(tool_uses=uses, text=text)

    @classmethod
    def reply(cls, text: str) -> Decision:
        return cls(text=text)

    @property
    def is_final(self) -> bool:
        return not self.tool_uses


class Policy(Protocol):
    """Decides the next model turn from the conversation so far."""

    @property
    def name(self) -> str: ...

    def decide(self, transcript: Transcript) -> Decision: ...


def result_is_error(output: Any) -> bool:
    """The repository's tool convention: ``{"ok": false, "error": ...}`` signals failure."""
    if isinstance(output, Mapping):
        if output.get("ok") is False:
            return True
        return "error" in output and "ok" not in output
    return False


def decode_tool_output(raw: Any) -> Any:
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw
    return raw


# ── Messages-API-shaped response objects ──────────────────────────────────


@dataclass(frozen=True, slots=True)
class TextBlock:
    text: str
    type: Literal["text"] = "text"


@dataclass(frozen=True, slots=True)
class ToolUseBlock:
    id: str
    name: str
    input: dict[str, Any]
    type: Literal["tool_use"] = "tool_use"


@dataclass(frozen=True, slots=True)
class ScriptedUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0


@dataclass(frozen=True, slots=True)
class ScriptedMessage:
    content: list[TextBlock | ToolUseBlock]
    stop_reason: Literal["tool_use", "end_turn"]
    model: str
    usage: ScriptedUsage = field(default_factory=ScriptedUsage)
    role: Literal["assistant"] = "assistant"
    type: Literal["message"] = "message"


# ── transcript reconstruction ─────────────────────────────────────────────


def _block_field(block: Any, name: str) -> Any:
    if isinstance(block, Mapping):
        return block.get(name)
    return getattr(block, name, None)


def _system_text(system: Any) -> str:
    if isinstance(system, str):
        return system
    if isinstance(system, Sequence):
        return "\n".join(str(_block_field(b, "text") or "") for b in system)
    return ""


def build_transcript(system: Any, messages: Sequence[Mapping[str, Any]]) -> Transcript:
    """Rebuild what the model has seen from a Messages-API ``messages`` list."""
    user_texts: list[str] = []
    pending: dict[str, tuple[int, str, Mapping[str, Any]]] = {}
    exchanges: list[Exchange] = []
    turn = 0
    for message in messages:
        role = message.get("role")
        content = message.get("content")
        if role == "assistant":
            blocks = (
                content if isinstance(content, Sequence) and not isinstance(content, str) else []
            )
            for block in blocks:
                if _block_field(block, "type") == "tool_use":
                    pending[str(_block_field(block, "id"))] = (
                        turn,
                        str(_block_field(block, "name")),
                        dict(_block_field(block, "input") or {}),
                    )
            turn += 1
        elif role == "user":
            if isinstance(content, str):
                user_texts.append(content)
                continue
            for block in content or []:
                kind = _block_field(block, "type")
                if kind == "text":
                    user_texts.append(str(_block_field(block, "text")))
                elif kind == "tool_result":
                    use_id = str(_block_field(block, "tool_use_id"))
                    raw = _block_field(block, "content")
                    if isinstance(raw, Sequence) and not isinstance(raw, str):
                        raw = "".join(str(_block_field(b, "text") or "") for b in raw)
                    raw_text = "" if raw is None else str(raw)
                    if use_id in pending:
                        t, name, args = pending.pop(use_id)
                        exchanges.append(
                            Exchange(
                                turn=t,
                                tool_use_id=use_id,
                                name=name,
                                input=args,
                                output=decode_tool_output(raw_text),
                                raw=raw_text,
                            )
                        )
    return Transcript(
        system=_system_text(system),
        user_texts=tuple(user_texts),
        exchanges=tuple(exchanges),
        turn=turn,
    )


# ── the client ────────────────────────────────────────────────────────────


class _ScriptedMessages:
    def __init__(self, client: ScriptedClient) -> None:
        self._client = client

    def create(self, **kwargs: Any) -> ScriptedMessage:
        return self._client.respond(**kwargs)


class ScriptedClient:
    """Duck-types ``anthropic.Anthropic`` for ``client.messages.create(...)``.

    Tool-use ids are deterministic (``toolu_<turn>_<k>``) so two runs of the
    same policy produce identical trajectories.
    """

    def __init__(self, policy: Policy, *, max_turns: int = 64) -> None:
        self.policy = policy
        self.max_turns = max_turns
        self.messages = _ScriptedMessages(self)
        self.requests: list[dict[str, Any]] = []

    @property
    def model(self) -> str:
        return f"scripted:{self.policy.name}"

    def respond(self, **kwargs: Any) -> ScriptedMessage:
        self.requests.append(kwargs)
        transcript = build_transcript(kwargs.get("system"), kwargs.get("messages") or [])
        if transcript.turn >= self.max_turns:
            raise RuntimeError(
                f"scripted policy {self.policy.name!r} exceeded {self.max_turns} turns"
            )
        decision = self.policy.decide(transcript)
        content: list[TextBlock | ToolUseBlock] = []
        if decision.text:
            content.append(TextBlock(text=decision.text))
        for k, use in enumerate(decision.tool_uses):
            content.append(
                ToolUseBlock(
                    id=f"toolu_{transcript.turn:02d}_{k:02d}",
                    name=use.name,
                    input=dict(use.input),
                )
            )
        return ScriptedMessage(
            content=content,
            stop_reason="end_turn" if decision.is_final else "tool_use",
            model=self.model,
        )
