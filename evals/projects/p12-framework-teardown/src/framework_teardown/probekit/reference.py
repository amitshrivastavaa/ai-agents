"""The reference agent loop: the comparison arm for every probe.

A deliberately small loop that does what each hypothesis calls correct:

- **Summarization** sends the *whole* prefix to the summarizer. It keeps the same
  number of recent messages as the framework and never splits a tool call from its
  result.
- **Tool errors** reach the model as the exception's type name only.
- **Tool retries** apply only to tools without side effects. A side-effecting tool
  that fails is reported to the model as *outcome unknown* and not retried.
- **Model calls** retry, then fall back, then raise. An outage never becomes an
  answer.
- **Resume** keeps a journal of completed tool calls, and runs only the calls the
  journal lacks.

It shares the scripted models, tools and recorder with the framework runtime, so the
only difference between arms is the loop itself.

**Planted flaws.** ``config["flaws"]`` switches on deliberate defects, one per
hypothesis, for the self-test. The probes must detect each one. Without flaws the loop
is the reference arm.

- ``trim``: summarizes only the last 4,000 tokens, starting at a user message, and
  writes a placeholder when nothing is left.
- ``leak``: forwards the exception text.
- ``retry_side_effects``: retries every tool.
- ``swallow_outage``: returns an error string when every model fails.
- ``no_journal``: re-runs the whole batch on resume.
"""

from __future__ import annotations

import math
from typing import Any

from framework_teardown.probekit.probes import ModelDown, Policy, ToolError, ToolSpec, World
from framework_teardown.probekit.trace import Msg, Recorder, canonical, msg

KEEP_MESSAGES = 20
SUMMARY_PREFIX = "Here is a summary of the conversation to date:\n\n"
SUMMARY_PROMPT = "Summarize the conversation below, keeping every constraint and fact.\n\n"
MAX_STEPS = 1_000


class Aborted(Exception):  # noqa: N818 - the name is recorded in stored trajectories
    """The run stopped on an error the loop does not handle."""


def approx_tokens(messages: list[Msg]) -> int:
    """About 4 characters a token, plus 3 per message (as LangChain's approximate counter)."""
    total = 0.0
    for m in messages:
        total += len(str(m.get("content") or "")) / 4 + 3
        for c in m.get("tool_calls") or []:
            total += len(canonical(c)) / 4
    return math.ceil(total)


class ReferenceLoop:
    def __init__(self, world: World, config: dict[str, Any], rec: Recorder) -> None:
        self.world = world
        self.config = config
        self.rec = rec
        self.tools = {t.name: t for t in world.tools}
        self.journal: dict[str, Msg] = {}
        self.flaws: set[str] = set(config.get("flaws", ()))

    # ----------------------------------------------------------------- models

    def _invoke(self, model: Policy, label: str, messages: list[Msg]) -> Msg:
        try:
            out = model(list(messages), list(self.tools))
        except ModelDown as e:
            self.rec.model_call(label, messages, None, f"ModelDown: {e}")
            raise
        self.rec.model_call(label, messages, out)
        return out

    def call_model(self, messages: list[Msg]) -> Msg:
        retries = int(self.config.get("model_retry", 0))
        for _ in range(retries + 1):
            try:
                return self._invoke(self.world.primary, "primary", messages)
            except ModelDown:
                continue
        if "swallow_outage" in self.flaws:
            # The defect: retries exhausted, the error becomes the answer, the fallback is skipped.
            return msg("assistant", "Model call failed after retries: ModelDown.")
        if self.config.get("model_fallback") and self.world.fallback is not None:
            try:
                return self._invoke(self.world.fallback, "fallback", messages)
            except ModelDown:
                pass
        raise Aborted("every model failed")

    # ------------------------------------------------------------------ tools

    def run_tool(self, call: dict[str, Any]) -> Msg:
        if call["id"] in self.journal and "no_journal" not in self.flaws:
            return self.journal[call["id"]]
        spec: ToolSpec = self.tools[call["name"]]
        retry = self.config.get("tool_retry")
        retriable = not spec.side_effect or "retry_side_effects" in self.flaws
        attempts = 1 + (int(retry.get("retries", 2)) if retry and retriable else 0)
        last: ToolError | None = None
        for _ in range(attempts):
            try:
                result = spec.fn(dict(call["args"]))
            except ToolError as e:
                self.rec.tool_attempt(spec.name, call["args"], None, f"{e.exc_type}: {e.message}")
                last = e
                continue
            self.rec.tool_attempt(spec.name, call["args"], result, None)
            out = msg("tool", result, tool_call_id=call["id"], status="success")
            self.journal[call["id"]] = out
            return out
        assert last is not None
        if self.config.get("tool_error") != "type_name":
            raise Aborted(f"{last.exc_type} in {spec.name}")
        note = (
            f"{spec.name} failed ({last.exc_type}); its outcome is unknown, "
            "so check before retrying."
            if spec.side_effect
            else f"{spec.name} failed ({last.exc_type})."
        )
        if "leak" in self.flaws:
            note = f"{spec.name} failed with {last.exc_type}: {last.message}. Please try again."
        out = msg("tool", note, tool_call_id=call["id"], status="error")
        self.journal[call["id"]] = out
        return out

    # ---------------------------------------------------------- summarization

    def maybe_summarize(self, history: list[Msg]) -> list[Msg]:
        cfg = self.config.get("summarization")
        if not cfg or self.world.summarizer is None:
            return history
        if approx_tokens(history) < int(cfg["trigger_tokens"]):
            return history
        start = 1 if history and history[0]["role"] == "system" else 0
        cut = max(start, len(history) - KEEP_MESSAGES)
        while cut > start and history[cut]["role"] == "tool":
            cut -= 1  # keep a tool result with the call that asked for it
        if cut <= start:
            return history
        prefix = history[start:cut]
        if "trim" in self.flaws:
            prefix = _trim_last(prefix, 4_000)
            if not prefix:
                placeholder = "Previous conversation was too long to summarize."
                return [*history[:start], msg("user", SUMMARY_PREFIX + placeholder), *history[cut:]]
        body = "\n".join(f"{m['role']}: {m['content']}" for m in prefix)
        prompt = [msg("user", SUMMARY_PROMPT + body)]
        summary = self._invoke(self.world.summarizer, "summarizer", prompt)
        return [*history[:start], msg("user", SUMMARY_PREFIX + summary["content"]), *history[cut:]]

    # -------------------------------------------------------------------- run

    def run_turn(self, history: list[Msg], pending: list[dict[str, Any]] | None = None) -> Msg:
        if pending:
            for call in pending:
                history.append(self.run_tool(call))
        for _ in range(MAX_STEPS):
            history[:] = self.maybe_summarize(history)
            out = self.call_model(history)
            history.append(out)
            if not out["tool_calls"]:
                return out
            for call in out["tool_calls"]:
                history.append(self.run_tool(call))
        raise Aborted("step limit")


def _trim_last(messages: list[Msg], max_tokens: int) -> list[Msg]:
    """The last messages within ``max_tokens``, starting at a user message."""
    kept: list[Msg] = []
    for m in reversed(messages):
        if approx_tokens([*kept, m]) > max_tokens:
            break
        kept.insert(0, m)
    while kept and kept[0]["role"] != "user":
        kept.pop(0)
    return kept


def run_reference(world: World, config: dict[str, Any], rec: Recorder) -> None:
    loop = ReferenceLoop(world, config, rec)
    history: list[Msg] = [msg("system", world.system)]
    final: Msg | None = None
    try:
        for turn in world.turns:
            history.append(msg("user", turn))
            try:
                final = loop.run_turn(history)
            except Aborted:
                if not (world.resume_after_failure and config.get("journal")):
                    raise
                # Resume: the last assistant message's calls that the journal lacks.
                rec.mark("resume")
                last = next(m for m in reversed(history) if m["role"] == "assistant")
                done = (
                    set()
                    if "no_journal" in loop.flaws
                    else {m["tool_call_id"] for m in history if m["role"] == "tool"}
                )
                pending = [c for c in last["tool_calls"] if c["id"] not in done]
                final = loop.run_turn(history, pending)
    except Aborted as e:
        rec.finish(status="raised", exception=f"Aborted: {e}", final=None, ledger=world.ledger)
        return
    rec.finish(status="returned", final=final["content"] if final else None, ledger=world.ledger)
