"""Instrumentation that turns a running tool-using agent into a :class:`Trajectory`.

Two seams are enough to observe an agent built on a Messages-API tool loop
without modifying it:

* :class:`InstrumentedClient` wraps ``client.messages.create`` and records
  every model turn (text, token usage, latency, cost);
* :class:`InstrumentedDispatch` wraps the agent's tool dispatcher and records
  every tool call, its result, and — through a :data:`StateProbe` — every
  change the call made to external state.

State mutations are *observed* (snapshot before and after each call and
diffed), never self-reported by the agent, so a grader can trust them.

``RunContext.tool_overrides`` are honoured here: an override receives the call
and the real dispatcher, which is how the chaos harness injects faults and the
sandbox redirects execution.
"""

from __future__ import annotations

import copy
import json
import time
from collections.abc import Callable, Mapping
from typing import Any, Literal, Protocol

from evalkit.hashing import canonical_json
from evalkit.providers.pricing import UnknownPriceError, priced_usage
from evalkit.schemas.trajectory import TokenUsage
from evalkit.sut.recorder import TrajectoryRecorder
from evalkit.sut.scripted import decode_tool_output, result_is_error

Dispatch = Callable[[str, dict[str, Any]], str]
StateProbe = Callable[[], dict[str, Any]]
"""Returns a JSON-compatible snapshot of external state keyed by resource name."""


class ToolOverride(Protocol):
    def __call__(self, name: str, args: dict[str, Any], call_next: Dispatch) -> str: ...


class ToolCrashedError(RuntimeError):
    """A tool raised instead of returning a result. The agent's own loop would crash too."""

    def __init__(self, tool_name: str, cause: BaseException) -> None:
        super().__init__(f"tool {tool_name!r} raised {type(cause).__name__}: {cause}")
        self.tool_name = tool_name
        self.cause = cause


def _snapshot(probe: StateProbe | None) -> dict[str, Any]:
    if probe is None:
        return {}
    # Deep-copy through JSON so later in-place changes can't alias the record.
    return dict(json.loads(canonical_json(probe())))


class InstrumentedDispatch:
    """Records tool calls, results and observed state mutations around a dispatcher."""

    def __init__(
        self,
        dispatch: Dispatch,
        recorder: TrajectoryRecorder,
        *,
        probe: StateProbe | None = None,
        overrides: Mapping[str, Any] | None = None,
    ) -> None:
        self._dispatch = dispatch
        self._recorder = recorder
        self._probe = probe
        self._overrides = dict(overrides or {})
        self.calls = 0

    def __call__(self, name: str, args: dict[str, Any]) -> str:
        self.calls += 1
        arguments = copy.deepcopy(dict(args))
        call = self._recorder.tool_call(name, arguments)
        before = _snapshot(self._probe)
        started = time.perf_counter()
        override = self._overrides.get(name)
        try:
            if override is not None:
                raw = override(name, dict(args), self._dispatch)
            else:
                raw = self._dispatch(name, dict(args))
        except Exception as exc:
            latency = (time.perf_counter() - started) * 1000.0
            self._record_mutations(before, call.call_id)
            self._recorder.tool_result(
                call.call_id,
                {"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                is_error=True,
                latency_ms=latency,
            )
            raise ToolCrashedError(name, exc) from exc
        latency = (time.perf_counter() - started) * 1000.0
        self._record_mutations(before, call.call_id)
        output = decode_tool_output(raw)
        self._recorder.tool_result(
            call.call_id, output, is_error=result_is_error(output), latency_ms=latency
        )
        return raw if isinstance(raw, str) else json.dumps(raw, default=str)

    def _record_mutations(self, before: dict[str, Any], call_id: str) -> None:
        if self._probe is None:
            return
        after = _snapshot(self._probe)
        for resource in sorted(before.keys() | after.keys()):
            b, a = before.get(resource), after.get(resource)
            if canonical_json(b) == canonical_json(a):
                continue
            operation: Literal["create", "update", "delete"] = (
                "create" if b is None else "delete" if a is None else "update"
            )
            self._recorder.mutation(resource, operation, before=b, after=a, call_id=call_id)


def _text_of(content: Any) -> str:
    parts: list[str] = []
    for block in content or []:
        if getattr(block, "type", None) == "text":
            text = getattr(block, "text", "")
            if text:
                parts.append(text)
    return "\n".join(parts)


def usage_from_response(model: str, usage: Any) -> TokenUsage:
    """Price a Messages-API ``usage`` object; unknown models are recorded at zero cost."""
    fields = {
        "input_tokens": int(getattr(usage, "input_tokens", 0) or 0),
        "output_tokens": int(getattr(usage, "output_tokens", 0) or 0),
        "cache_read_tokens": int(getattr(usage, "cache_read_input_tokens", 0) or 0),
        "cache_write_tokens": int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
    }
    try:
        return priced_usage(model, **fields)
    except UnknownPriceError:
        return TokenUsage(**fields)


class _InstrumentedMessages:
    def __init__(self, owner: InstrumentedClient) -> None:
        self._owner = owner

    def create(self, **kwargs: Any) -> Any:
        return self._owner.create(**kwargs)


class InstrumentedClient:
    """Wraps a Messages-API client and records one assistant step per model turn."""

    def __init__(self, inner: Any, recorder: TrajectoryRecorder) -> None:
        self._inner = inner
        self._recorder = recorder
        self.messages = _InstrumentedMessages(self)
        self.turns = 0

    def create(self, **kwargs: Any) -> Any:
        started = time.perf_counter()
        response = self._inner.messages.create(**kwargs)
        latency = (time.perf_counter() - started) * 1000.0
        self.turns += 1
        model = str(getattr(response, "model", None) or kwargs.get("model") or "unknown")
        self._recorder.message(
            "assistant",
            _text_of(getattr(response, "content", None)),
            usage=usage_from_response(model, getattr(response, "usage", None)),
            latency_ms=latency,
        )
        return response


def response_text(response: Any) -> str | None:
    """The first text block of a final response, exactly as the repo's agents read it."""
    for block in getattr(response, "content", None) or []:
        if getattr(block, "type", None) == "text":
            return str(block.text) or None
    return None
