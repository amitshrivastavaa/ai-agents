"""Normalised messages and replayable trajectories.

Every runtime, the framework under study and the reference loop alike, converts what
it sends to a model into plain dicts (``Msg``) and records each model call, tool
attempt and invocation in a :class:`Recorder`. Messages are stored once in a table
keyed by content hash, and calls refer to them by hash, so a 200-step run whose
context grows with every step is stored in linear rather than quadratic space.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

Msg = dict[str, Any]
"""``{"role": system|user|assistant|tool, "content": str, "tool_calls": [...],
"tool_call_id": str|None, "status": str|None}``"""

ROLES = ("system", "user", "assistant", "tool")


def msg(
    role: str,
    content: str = "",
    *,
    tool_calls: list[dict[str, Any]] | None = None,
    tool_call_id: str | None = None,
    status: str | None = None,
) -> Msg:
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}")
    return {
        "role": role,
        "content": content,
        "tool_calls": list(tool_calls or []),
        "tool_call_id": tool_call_id,
        "status": status,
    }


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(obj: Any, length: int = 16) -> str:
    return hashlib.sha256(canonical(obj).encode()).hexdigest()[:length]


def text_of(messages: list[Msg]) -> str:
    """Everything a model can read in ``messages``: contents and tool-call arguments."""
    parts: list[str] = []
    for m in messages:
        parts.append(str(m.get("content") or ""))
        for c in m.get("tool_calls") or []:
            parts.append(canonical(c.get("args", {})))
    return "\n".join(parts)


class Recorder:
    """Collects one episode's trajectory."""

    def __init__(self) -> None:
        self.messages: dict[str, Msg] = {}
        self.events: list[dict[str, Any]] = []
        self.outcome: dict[str, Any] = {}

    def _ref(self, m: Msg) -> str:
        h = digest(m)
        self.messages.setdefault(h, m)
        return h

    def model_call(
        self, model: str, inputs: list[Msg], output: Msg | None, error: str | None = None
    ) -> None:
        self.events.append(
            {
                "type": "model",
                "model": model,
                "input": [self._ref(m) for m in inputs],
                "output": self._ref(output) if output is not None else None,
                "error": error,
            }
        )

    def tool_attempt(
        self, name: str, args: dict[str, Any], result: str | None, error: str | None
    ) -> None:
        self.events.append(
            {"type": "tool", "name": name, "args": args, "result": result, "error": error}
        )

    def mark(self, what: str, **data: Any) -> None:
        self.events.append({"type": "mark", "what": what, **data})

    def finish(self, **outcome: Any) -> None:
        self.outcome = outcome

    # ------------------------------------------------------------- reading back

    def calls(self, model: str | None = None) -> list[dict[str, Any]]:
        return [
            e
            for e in self.events
            if e["type"] == "model" and (model is None or e["model"] == model)
        ]

    def inputs(self, call: dict[str, Any]) -> list[Msg]:
        return [self.messages[h] for h in call["input"]]

    def output(self, call: dict[str, Any]) -> Msg | None:
        return None if call["output"] is None else self.messages[call["output"]]

    def tools(self, name: str | None = None) -> list[dict[str, Any]]:
        return [
            e for e in self.events if e["type"] == "tool" and (name is None or e["name"] == name)
        ]

    def to_dict(self) -> dict[str, Any]:
        body = {"messages": self.messages, "events": self.events, "outcome": self.outcome}
        return {**body, "hash": trajectory_hash(body)}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Recorder:
        r = cls()
        r.messages = dict(d["messages"])
        r.events = list(d["events"])
        r.outcome = dict(d["outcome"])
        return r


def scheduling_invariant(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``events`` with each run of consecutive tool attempts in a canonical order.

    A runtime that executes a parallel batch concurrently records the attempts in
    completion order, which depends on thread scheduling. The order inside a batch
    carries no meaning for any outcome here (they are scored from the ledger, the
    model's inputs and the final state), so the hash ignores it. The stored trajectory
    keeps the order as it happened.
    """
    out: list[dict[str, Any]] = []
    run: list[dict[str, Any]] = []
    for e in [*events, {"type": "__end__"}]:
        if e.get("type") == "tool":
            run.append(e)
            continue
        out.extend(sorted(run, key=canonical))
        run = []
        if e["type"] != "__end__":
            out.append(e)
    return out


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def trajectory_hash(body: dict[str, Any]) -> str:
    """The episode's identity for replay and the determinism check.

    Two kinds of run-to-run noise are factored out, and nothing else is:

    - the order of tool attempts inside one concurrent batch (:func:`scheduling_invariant`);
    - random UUIDs. Some runtime versions put message ids such as ``lc_<uuid4>`` into
      prompt text (langchain 1.0.0's summarization prompt embeds each message's repr).

    Message hashes are recomputed from the scrubbed text, so a UUID changes neither a
    message nor any event that points to it.
    """
    remap: dict[str, str] = {}
    messages: dict[str, Any] = {}
    for key in sorted(body["messages"]):
        scrubbed = json.loads(_UUID.sub("<uuid>", canonical(body["messages"][key])))
        remap[key] = digest(scrubbed)
        messages[remap[key]] = scrubbed

    def rewrite(e: dict[str, Any]) -> dict[str, Any]:
        out = dict(e)
        for field in ("input",):
            if isinstance(out.get(field), list):
                out[field] = [remap.get(k, k) for k in out[field]]
        if isinstance(out.get("output"), str):
            out["output"] = remap.get(out["output"], out["output"])
        scrubbed: dict[str, Any] = json.loads(_UUID.sub("<uuid>", canonical(out)))
        return scrubbed

    events = [rewrite(e) for e in scheduling_invariant(list(body["events"]))]
    outcome = json.loads(_UUID.sub("<uuid>", canonical(body["outcome"])))
    return digest({"messages": messages, "events": events, "outcome": outcome}, 32)
