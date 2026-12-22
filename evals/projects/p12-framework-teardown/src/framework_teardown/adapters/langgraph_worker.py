"""Runs probe episodes through LangChain's ``create_agent`` (LangGraph runtime).

Executed as a script by the Python interpreter of one version's environment, where
the framework is installed and evalkit is not. It imports only the standard library,
the framework, and ``framework_teardown.probekit``, which it finds through the source
directory passed in the job.

Protocol:
- **stdin:** one JSON object, ``{"src": <path>, "jobs": [{probe, arm, params, seed}]}``.
- **stdout:** one JSON line per episode, preceded by a line describing the
  environment.
"""

from __future__ import annotations

import builtins
import importlib.metadata
import inspect
import json
import platform
import sys
import traceback
from typing import Any


def _versions() -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for dist in (
        "langchain",
        "langgraph",
        "langchain-core",
        "langgraph-prebuilt",
        "langgraph-checkpoint",
    ):
        try:
            out[dist] = importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            out[dist] = None
    out["python"] = platform.python_version()
    return out


def main() -> int:
    job = json.loads(sys.stdin.read())
    sys.path.insert(0, job["src"])

    from langchain.agents import create_agent
    from langchain.agents import middleware as mw
    from langchain_core.language_models import BaseChatModel
    from langchain_core.messages import (
        AIMessage,
        BaseMessage,
        HumanMessage,
        SystemMessage,
        ToolMessage,
    )
    from langchain_core.outputs import ChatGeneration, ChatResult
    from langchain_core.tools import StructuredTool
    from langgraph.checkpoint.memory import InMemorySaver
    from pydantic import PrivateAttr, create_model

    from framework_teardown.probekit.probes import ModelDown, Policy, ToolError, World, get_probe
    from framework_teardown.probekit.trace import Msg, Recorder, msg

    def emit(obj: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
        sys.stdout.flush()

    exported = {name for name in dir(mw) if name[:1].isupper()}
    emit({"kind": "env", "versions": _versions(), "middleware": sorted(exported)})

    def text(content: Any) -> str:
        if isinstance(content, str):
            return content
        parts = []
        for block in content or []:
            parts.append(block.get("text", "") if isinstance(block, dict) else str(block))
        return "".join(parts)

    def to_msg(m: BaseMessage) -> Msg:
        if isinstance(m, SystemMessage):
            return msg("system", text(m.content))
        if isinstance(m, HumanMessage):
            return msg("user", text(m.content))
        if isinstance(m, AIMessage):
            calls = [
                {"id": c.get("id"), "name": c["name"], "args": c["args"]} for c in m.tool_calls
            ]
            return msg("assistant", text(m.content), tool_calls=calls)
        if isinstance(m, ToolMessage):
            return msg(
                "tool",
                text(m.content),
                tool_call_id=m.tool_call_id,
                status=getattr(m, "status", None),
            )
        return msg("user", text(getattr(m, "content", "")))

    def from_msg(m: Msg) -> AIMessage:
        return AIMessage(
            content=m["content"],
            tool_calls=[
                {"id": c["id"], "name": c["name"], "args": c["args"], "type": "tool_call"}
                for c in m["tool_calls"]
            ],
        )

    class Scripted(BaseChatModel):
        """A chat model whose replies come from a probe's policy."""

        label: str
        _policy: Any = PrivateAttr()
        _rec: Any = PrivateAttr()
        _tools: list[str] = PrivateAttr(default_factory=list)

        @property
        def _llm_type(self) -> str:
            return f"scripted-{self.label}"

        def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
            self._tools = [getattr(t, "name", None) or str(t) for t in tools]
            return self

        def _generate(
            self, messages: Any, stop: Any = None, run_manager: Any = None, **kw: Any
        ) -> ChatResult:
            inputs = [to_msg(m) for m in messages]
            try:
                out = self._policy(inputs, list(self._tools))
            except ModelDown as e:
                self._rec.model_call(self.label, inputs, None, f"ModelDown: {e}")
                raise ConnectionError(str(e)) from None
            self._rec.model_call(self.label, inputs, out)
            return ChatResult(generations=[ChatGeneration(message=from_msg(out))])

    def scripted(label: str, policy: Policy, rec: Recorder) -> Scripted:
        model = Scripted(label=label)
        model._policy = policy
        model._rec = rec
        return model

    def lc_tool(spec: Any, rec: Recorder) -> StructuredTool:
        fields = {k: ((int if v == "int" else str), ...) for k, v in spec.params.items()}
        schema = create_model(f"{spec.name}_args", **fields)  # type: ignore[call-overload]

        def run(**kwargs: Any) -> str:
            try:
                result = spec.fn(kwargs)
            except ToolError as e:
                rec.tool_attempt(spec.name, kwargs, None, f"{e.exc_type}: {e.message}")
                raise getattr(builtins, e.exc_type)(e.message) from None
            rec.tool_attempt(spec.name, kwargs, result, None)
            return result

        return StructuredTool.from_function(
            func=run, name=spec.name, description=spec.doc, args_schema=schema
        )

    def kwargs_for(cls: Any, wanted: dict[str, Any]) -> dict[str, Any]:
        params = inspect.signature(cls.__init__).parameters
        return {k: v for k, v in wanted.items() if k in params}

    def summarization(cfg: dict[str, Any], model: Scripted) -> Any:
        cls = mw.SummarizationMiddleware
        params = inspect.signature(cls.__init__).parameters
        kw: dict[str, Any] = {"model": model}
        if "trigger" in params:
            kw["trigger"] = ("tokens", cfg["trigger_tokens"])
        else:  # the 1.0-era name of the same setting
            kw["max_tokens_before_summary"] = cfg["trigger_tokens"]
        if cfg["trim"] is None:
            if "trim_tokens_to_summarize" not in params:
                raise NotImplementedError("trim_tokens_to_summarize is not configurable")
            kw["trim_tokens_to_summarize"] = None
        return cls(**kw)

    no_wait = {"initial_delay": 0.0, "jitter": False, "max_delay": 0.0}

    def build_middleware(config: dict[str, Any], world: World, rec: Recorder) -> list[Any]:
        stack: list[Any] = []
        if "summarization" in config:
            assert world.summarizer is not None
            stack.append(
                summarization(
                    config["summarization"], scripted("summarizer", world.summarizer, rec)
                )
            )
        if "tool_retry" in config:
            kw = dict(no_wait)
            if config["tool_retry"].get("tools") is not None:
                kw["tools"] = config["tool_retry"]["tools"]
            stack.append(mw.ToolRetryMiddleware(**kwargs_for(mw.ToolRetryMiddleware, kw)))
        if config.get("tool_error") == "type_name":
            stack.append(mw.ToolErrorMiddleware(on_error=lambda exc, req: f"{type(exc).__name__}"))
        for name in config.get("model_middleware", []):
            if name == "retry":
                stack.append(
                    mw.ModelRetryMiddleware(**kwargs_for(mw.ModelRetryMiddleware, no_wait))
                )
            elif name == "fallback":
                assert world.fallback is not None
                stack.append(mw.ModelFallbackMiddleware(scripted("fallback", world.fallback, rec)))
        return stack

    def run_episode(
        probe_id: str, arm_id: str, params: dict[str, Any], seed: int
    ) -> dict[str, Any]:
        probe = get_probe(probe_id)
        arm = probe.arm(arm_id)
        base = {"kind": "episode", "probe": probe_id, "arm": arm_id, "params": params, "seed": seed}
        missing = [r for r in arm.requires if r not in exported]
        if missing:
            return {
                **base,
                "status": "not_applicable",
                "error": f"not in this version: {', '.join(missing)}",
            }
        world = probe.build(seed, params)
        rec = Recorder()
        try:
            middleware = build_middleware(arm.config, world, rec)
        except NotImplementedError as e:
            return {**base, "status": "not_applicable", "error": str(e)}
        agent = create_agent(
            scripted("primary", world.primary, rec),
            [lc_tool(t, rec) for t in world.tools],
            system_prompt=world.system,
            middleware=middleware,
            checkpointer=InMemorySaver(),
        )
        cfg = {"configurable": {"thread_id": f"{probe_id}-{seed}"}, "recursion_limit": 10_000}
        out: dict[str, Any] | None = None
        try:
            for turn in world.turns:
                try:
                    out = agent.invoke({"messages": [HumanMessage(turn)]}, cfg)
                except Exception:
                    if not (world.resume_after_failure and arm.config.get("checkpointer")):
                        raise
                    rec.mark("resume")
                    out = agent.invoke(None, cfg)
        except Exception as e:  # the framework let the run raise: that is an outcome
            rec.finish(
                status="raised",
                exception=f"{type(e).__name__}: {e}"[:500],
                final=None,
                ledger=world.ledger,
            )
        else:
            last = out["messages"][-1] if out and out.get("messages") else None
            rec.finish(
                status="returned",
                final=text(last.content) if last is not None else None,
                ledger=world.ledger,
            )
        return {**base, "status": "ok", "facts": world.facts, "trajectory": rec.to_dict()}

    for j in job["jobs"]:
        try:
            emit(run_episode(j["probe"], j["arm"], j["params"], int(j["seed"])))
        except Exception:
            emit(
                {
                    "kind": "episode",
                    "probe": j["probe"],
                    "arm": j["arm"],
                    "params": j["params"],
                    "seed": j["seed"],
                    "status": "harness_error",
                    "error": traceback.format_exc()[-2000:],
                }
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
