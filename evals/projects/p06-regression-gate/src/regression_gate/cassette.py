"""Record and replay the model side of an agent run (a "cassette").

A golden run records, for every ``client.messages.create`` call the agent
made, a fingerprint of the request and the full response. On replay the PR
build's agent code runs for real (prompt rendering, tool schemas, tool
execution, loop, output parsing); only the *model* is replaced, by
:class:`CassetteClient`, which serves the recorded response while the agent
keeps sending the request that was recorded.

The first request that differs is a :class:`Divergence`, classified by what
changed (system prompt, tool schemas, the rendered user input, a tool's
output, …). From that turn on the recorded responses no longer apply: the
client hands the conversation to a *fallback* driver (the golden's own
scripted policy, or a live model when allowed) or, with no fallback, raises
:class:`CassetteMissError` so the case is reported as unreplayable instead of
being silently graded on stale model output.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal

from pydantic import Field

from evalkit.hashing import stable_hash
from evalkit.schemas import Contract

DivergenceKind = Literal[
    "model",
    "system_prompt",
    "tools",
    "request_params",
    "user_input",
    "tool_result",
    "conversation",
    "extra_turn",
    "ended_early",
]

DIVERGENCE_HELP: dict[str, str] = {
    "model": "the model the agent asks for changed",
    "system_prompt": "the system prompt changed",
    "tools": "the tool schemas changed",
    "request_params": "request parameters changed (max_tokens, thinking, output schema)",
    "user_input": "the rendered user message changed",
    "tool_result": "a tool returned different output than when the golden was recorded",
    "conversation": "the conversation history changed",
    "extra_turn": "the agent asked the model for more turns than were recorded",
    "ended_early": "the agent stopped before using every recorded model turn",
}

ClientFactory = Callable[[], Any]

_HASH_LEN = 16


# ── canonical forms ───────────────────────────────────────────────────────


def to_plain(value: Any) -> Any:
    """JSON-native form of a request/response value (SDK models, dataclasses, dicts)."""
    if isinstance(value, Mapping):
        return {str(k): to_plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_plain(v) for v in value]
    dump = getattr(value, "model_dump", None)
    if callable(dump):  # anthropic SDK (pydantic) objects
        return to_plain(dump(mode="json", exclude_none=True))
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return to_plain(dataclasses.asdict(value))
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"cannot canonicalise {type(value).__name__} in a model request")


def _h(value: Any) -> str:
    return stable_hash(to_plain(value), length=_HASH_LEN)


_PARAM_KEYS_EXCLUDED = frozenset({"model", "system", "tools", "messages"})


class RequestFingerprint(Contract):
    """Content hashes of one Messages-API request, part by part, so drift can be located."""

    model: str
    system: str
    tools: str
    params: str
    messages: tuple[str, ...]
    """One hash per message, in order."""

    @classmethod
    def of(cls, kwargs: Mapping[str, Any]) -> RequestFingerprint:
        params = {k: v for k, v in kwargs.items() if k not in _PARAM_KEYS_EXCLUDED}
        return cls(
            model=str(kwargs.get("model", "")),
            system=_h(kwargs.get("system")),
            tools=_h(kwargs.get("tools") or []),
            params=_h(params),
            messages=tuple(_h(m) for m in kwargs.get("messages") or []),
        )


def _tool_names_in(message: Mapping[str, Any], messages: Sequence[Any]) -> list[str]:
    """Names of the tools whose results ``message`` carries (looked up by tool_use id)."""
    content = message.get("content")
    if not isinstance(content, (list, tuple)):
        return []
    ids = [
        str(b.get("tool_use_id"))
        for b in (to_plain(x) for x in content)
        if isinstance(b, dict) and b.get("type") == "tool_result"
    ]
    names: dict[str, str] = {}
    for m in messages:
        plain = to_plain(m)
        if plain.get("role") != "assistant" or not isinstance(plain.get("content"), list):
            continue
        for block in plain["content"]:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                names[str(block.get("id"))] = str(block.get("name"))
    return sorted({names.get(i, "?") for i in ids})


def classify(
    recorded: RequestFingerprint, actual: RequestFingerprint, messages: Sequence[Any]
) -> tuple[DivergenceKind, str]:
    """What differs between a recorded and an actual request, most fundamental first."""
    if recorded.model != actual.model:
        return "model", f"{recorded.model!r} → {actual.model!r}"
    if recorded.system != actual.system:
        return "system_prompt", "system prompt hash differs"
    if recorded.tools != actual.tools:
        return "tools", "tool schema hash differs"
    if recorded.params != actual.params:
        return "request_params", "request parameter hash differs"
    for i, (r, a) in enumerate(zip(recorded.messages, actual.messages, strict=False)):
        if r == a:
            continue
        message = to_plain(messages[i]) if i < len(messages) else {}
        if i == 0:
            return "user_input", "first user message differs"
        if message.get("role") == "user":
            tools = _tool_names_in(message, messages[:i])
            if tools:
                return "tool_result", f"message {i}: output of {', '.join(tools)} differs"
        return "conversation", f"message {i} differs"
    return "conversation", (
        f"conversation length {len(actual.messages)} ≠ recorded {len(recorded.messages)}"
    )


# ── recorded responses ────────────────────────────────────────────────────


class RecordedResponse(Contract):
    content: tuple[dict[str, Any], ...]
    stop_reason: str | None
    model: str
    usage: dict[str, int] = Field(default_factory=dict)


class RecordedExchange(Contract):
    request: RequestFingerprint
    response: RecordedResponse


_USAGE_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)


def record_response(response: Any) -> RecordedResponse:
    usage = getattr(response, "usage", None)
    return RecordedResponse(
        content=tuple(to_plain(b) for b in getattr(response, "content", None) or ()),
        stop_reason=getattr(response, "stop_reason", None),
        model=str(getattr(response, "model", "") or ""),
        usage={f: int(getattr(usage, f, 0) or 0) for f in _USAGE_FIELDS} if usage else {},
    )


class ReplayBlock(dict[str, Any]):
    """A recorded content block: a plain dict (so it can be sent back to the API)
    that also answers attribute access the way SDK blocks do (``block.type``)."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


@dataclasses.dataclass(frozen=True, slots=True)
class ReplayUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0


@dataclasses.dataclass(frozen=True, slots=True)
class ReplayMessage:
    content: list[ReplayBlock]
    stop_reason: str | None
    model: str
    usage: ReplayUsage
    role: str = "assistant"
    type: str = "message"

    @classmethod
    def of(cls, recorded: RecordedResponse) -> ReplayMessage:
        return cls(
            content=[ReplayBlock(b) for b in recorded.content],
            stop_reason=recorded.stop_reason,
            model=recorded.model,
            usage=ReplayUsage(**{k: v for k, v in recorded.usage.items() if k in _USAGE_FIELDS}),
        )


# ── clients ───────────────────────────────────────────────────────────────


class _Messages:
    def __init__(self, create: Callable[..., Any]) -> None:
        self.create = create


class RecordingClient:
    """Wraps a client and records every exchange (request fingerprint taken before the call,
    because the agent mutates its ``messages`` list in place afterwards)."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.exchanges: list[RecordedExchange] = []
        self.messages = _Messages(self._create)

    def _create(self, **kwargs: Any) -> Any:
        request = RequestFingerprint.of(kwargs)
        response = self._inner.messages.create(**kwargs)
        self.exchanges.append(RecordedExchange(request=request, response=record_response(response)))
        return response


class Divergence(Contract):
    turn: int
    kind: DivergenceKind
    detail: str


class CassetteMissError(RuntimeError):
    """The agent's request no longer matches the recording and no fallback may answer it."""

    def __init__(self, divergence: Divergence) -> None:
        super().__init__(
            f"cassette miss at turn {divergence.turn} ({divergence.kind}): {divergence.detail}"
        )
        self.divergence = divergence


class CassetteClient:
    """Serves recorded responses while requests match; hands over to ``fallback`` after."""

    def __init__(
        self, exchanges: Sequence[RecordedExchange], *, fallback: ClientFactory | None = None
    ) -> None:
        self._exchanges = tuple(exchanges)
        self._fallback_factory = fallback
        self._fallback: Any = None
        self.turns = 0
        self.served = 0
        self.divergence: Divergence | None = None
        self.messages = _Messages(self._create)

    @property
    def fallback_turns(self) -> int:
        return self.turns - self.served

    def finish(self) -> Divergence | None:
        """The run's divergence, including an early stop that never sent a differing request."""
        if self.divergence is None and self.served < len(self._exchanges):
            self.divergence = Divergence(
                turn=self.served,
                kind="ended_early",
                detail=f"used {self.served} of {len(self._exchanges)} recorded turns",
            )
        return self.divergence

    def _create(self, **kwargs: Any) -> Any:
        turn = self.turns
        self.turns += 1
        if self.divergence is None:
            actual = RequestFingerprint.of(kwargs)
            if turn < len(self._exchanges):
                recorded = self._exchanges[turn]
                if recorded.request == actual:
                    self.served += 1
                    return ReplayMessage.of(recorded.response)
                kind, detail = classify(recorded.request, actual, kwargs.get("messages") or [])
            else:
                kind, detail = "extra_turn", f"turn {turn} was not recorded"
            self.divergence = Divergence(turn=turn, kind=kind, detail=detail)
        if self._fallback_factory is None:
            raise CassetteMissError(self.divergence)
        if self._fallback is None:
            self._fallback = self._fallback_factory()
        return self._fallback.messages.create(**kwargs)
