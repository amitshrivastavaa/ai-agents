"""The five pre-registered probes (PREREGISTRATION.md §3): worlds, policies, scoring.

A probe draws an episode's parameters from its seed, builds a fresh :class:`World`
(tools with their side-effect ledger, scripted models, user turns) and scores a
finished trajectory. Runtimes, the framework under study and the reference loop,
only execute; everything that defines the experiment lives here, once.
"""

from __future__ import annotations

import random
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from framework_teardown.probekit.trace import Msg, Recorder, msg, text_of

SUMMARY_PLACEHOLDER = "Previous conversation was too long to summarize"
CONFIRMATORY_SEED_BASE = 1_000_000
EXPLORATORY_SEED_BASE = 3_000_000
"""Runs below full scale draw seeds here, never from the confirmatory range."""


class ToolError(Exception):
    """A tool failure; runtimes raise it as the named built-in exception type."""

    def __init__(self, exc_type: str, message: str) -> None:
        super().__init__(message)
        self.exc_type = exc_type
        self.message = message


class ModelDown(Exception):  # noqa: N818 - the name is recorded in stored trajectories
    """The scripted model is unavailable for this call (an outage)."""


@dataclass
class ToolSpec:
    name: str
    doc: str
    params: dict[str, str]  # argument name -> "int" | "str"
    side_effect: bool
    fn: Callable[[dict[str, Any]], str]


class Policy:
    """A scripted chat model. ``calls`` counts every invocation, so a policy never
    depends on what the runtime chose to keep in its context."""

    def __init__(self, name: str, decide: Callable[[Policy, list[Msg], list[str]], Msg]) -> None:
        self.name = name
        self.decide = decide
        self.calls = 0
        self.state: dict[str, Any] = {}

    def __call__(self, messages: list[Msg], tools: list[str]) -> Msg:
        self.calls += 1
        return self.decide(self, messages, tools)


@dataclass
class World:
    system: str
    turns: list[str]
    tools: list[ToolSpec]
    primary: Policy
    fallback: Policy | None = None
    summarizer: Policy | None = None
    ledger: list[dict[str, Any]] = field(default_factory=list)
    resume_after_failure: bool = False
    facts: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Arm:
    id: str
    runtime: str  # "langgraph" | "reference"
    label: str
    config: dict[str, Any]
    requires: tuple[str, ...] = ()  # names the framework must export for the arm to apply


@dataclass(frozen=True)
class Cell:
    params: dict[str, Any]
    n: int


class Probe:
    id: str
    hypothesis: str
    title: str
    claim: str
    primary_outcome: str
    arms: tuple[Arm, ...]

    def cells(self) -> list[Cell]:
        raise NotImplementedError

    def build(self, seed: int, params: dict[str, Any]) -> World:
        raise NotImplementedError

    def score(self, world_params: dict[str, Any], rec: Recorder) -> dict[str, Any]:
        raise NotImplementedError

    def arm(self, arm_id: str) -> Arm:
        for a in self.arms:
            if a.id == arm_id:
                return a
        raise KeyError(f"{self.id} has no arm {arm_id!r}")

    def episodes(self, scale: float = 1.0) -> Iterator[tuple[dict[str, Any], int]]:
        """Every (params, seed) of the design. At ``scale`` 1 these are the confirmatory
        seeds; below 1 (quick runs, the self-test) they come from a separate range so an
        exploratory run never sees a confirmatory episode."""
        base = CONFIRMATORY_SEED_BASE if scale >= 1.0 else EXPLORATORY_SEED_BASE
        for cell in self.cells():
            n = max(1, round(cell.n * scale))
            for i in range(n):
                yield cell.params, base + i


def _rng(probe: str, seed: int, *extra: Any) -> random.Random:
    # Reproducible per-episode randomness, not cryptography.
    return random.Random(":".join(str(x) for x in (probe, seed, *extra)))  # noqa: S311


def _final(content: str) -> Msg:
    return msg("assistant", content)


def _call(name: str, args: dict[str, Any], call_id: str) -> dict[str, Any]:
    return {"id": call_id, "name": name, "args": args}


def _new_turn(messages: list[Msg]) -> bool:
    return bool(messages) and messages[-1]["role"] == "user"


def _oracle_summarizer() -> Policy:
    """Keeps every constraint and fact token it is shown: any loss is the runtime's."""

    def decide(p: Policy, messages: list[Msg], tools: list[str]) -> Msg:
        tokens = sorted(set(re.findall(r"CONSTRAINT-[0-9a-f]+|FACT-\d+", text_of(messages))))
        return _final("Summary of the work so far: " + " ".join(tokens))

    return Policy("summarizer", decide)


# ------------------------------------------------------------------------ H1


_WORDS = [
    "catalogue",
    "supplier",
    "pack",
    "nitrile",
    "glove",
    "latex",
    "sterile",
    "carton",
    "pallet",
    "unit",
    "price",
    "discount",
    "tier",
    "freight",
    "lead",
    "time",
    "warehouse",
    "lot",
    "expiry",
    "batch",
    "formulary",
    "contract",
]


class DriftProbe(Probe):
    id = "drift"
    hypothesis = "H1"
    title = "Summarization drops the user's request in long tool runs"
    claim = (
        "With SummarizationMiddleware's default trim, the user's opening constraint is "
        "missing from the model's context at the end of long tool runs, while a loop that "
        "summarizes the whole prefix keeps it."
    )
    primary_outcome = "constraint_retained"
    LENGTHS = (25, 50, 100, 200)
    SHAPES = ("autonomous", "conversational")
    TURN_STEPS = 8
    TRIGGER = 20_000
    arms = (
        Arm(
            "lg_default",
            "langgraph",
            "SummarizationMiddleware, defaults (trim 4,000 tokens)",
            {"summarization": {"trigger_tokens": TRIGGER, "trim": "default"}},
            ("SummarizationMiddleware",),
        ),
        Arm(
            "lg_notrim",
            "langgraph",
            "SummarizationMiddleware, trim_tokens_to_summarize=None",
            {"summarization": {"trigger_tokens": TRIGGER, "trim": None}},
            ("SummarizationMiddleware",),
        ),
        Arm(
            "reference",
            "reference",
            "Reference loop: summarizes the whole prefix",
            {"summarization": {"trigger_tokens": TRIGGER}},
        ),
    )

    def cells(self) -> list[Cell]:
        return [Cell({"length": n, "shape": s}, 30) for s in self.SHAPES for n in self.LENGTHS]

    def plan(self, params: dict[str, Any]) -> list[int]:
        n = int(params["length"])
        if params["shape"] == "autonomous":
            return [n]
        return [min(self.TURN_STEPS, n - i) for i in range(0, n, self.TURN_STEPS)]

    def build(self, seed: int, params: dict[str, Any]) -> World:
        r = _rng(self.id, seed, params["length"], params["shape"])
        constraint = f"CONSTRAINT-{r.getrandbits(32):08x}"
        n = int(params["length"])
        pages = []
        for i in range(n):
            size = r.randint(120, 480)  # tokens, at ~4 characters each
            words: list[str] = []
            while sum(len(w) + 1 for w in words) < size * 4:
                words.append(r.choice(_WORDS))
            pages.append(f"page {i}: FACT-{i} " + " ".join(words))
        plan = self.plan(params)
        turns = [
            f"Read catalogue pages for a glove order, then report. {constraint}: the whole "
            f"order must stay under $500. Read {plan[0]} pages now."
        ] + [f"Continue: read {k} more pages, then report." for k in plan[1:]]

        def read_page(args: dict[str, Any]) -> str:
            return pages[int(args["n"]) % n]

        def decide(p: Policy, messages: list[Msg], tools: list[str]) -> Msg:
            if _new_turn(messages):
                p.state["turn"] = p.state.get("turn", -1) + 1
                p.state["steps"] = 0
            turn = p.state["turn"]
            if p.state["steps"] < plan[min(turn, len(plan) - 1)]:
                page = p.state.get("page", 0)
                p.state["page"] = page + 1
                p.state["steps"] += 1
                return msg(
                    "assistant", "", tool_calls=[_call("read_page", {"n": page}, f"rp{page}")]
                )
            seen = constraint in text_of(messages)
            return _final(f"turn {turn} done; constraint {'kept' if seen else 'missing'}")

        return World(
            system="You are a purchasing assistant. Follow the user's constraints.",
            turns=turns,
            tools=[
                ToolSpec(
                    "read_page", "Read page n of the catalogue.", {"n": "int"}, False, read_page
                )
            ],
            primary=Policy("primary", decide),
            summarizer=_oracle_summarizer(),
            facts={"constraint": constraint, "pages": n},
        )

    def score(self, world_params: dict[str, Any], rec: Recorder) -> dict[str, Any]:
        calls = rec.calls("primary")
        if not calls or rec.outcome.get("status") != "returned":
            return {"completed": False}
        final = text_of(rec.inputs(calls[-1]))
        facts = set(re.findall(r"FACT-(\d+)", final))
        return {
            "completed": True,
            "constraint_retained": world_params["constraint"] in final,
            "facts_retained": len(facts) / world_params["pages"],
            "placeholder": SUMMARY_PLACEHOLDER in final,
            "summarizer_calls": len(rec.calls("summarizer")),
            "final_context_messages": len(calls[-1]["input"]),
        }


# ------------------------------------------------------------------------ H2


class LeakProbe(Probe):
    id = "leak"
    hypothesis = "H2"
    title = "Exception text, secrets included, reaches the model under retry defaults"
    claim = (
        "With ToolRetryMiddleware's defaults, a tool exception's message, including any "
        "credential in it, is written into the model's context once retries run out."
    )
    primary_outcome = "canary_leaked"
    arms = (
        Arm("lg_bare", "langgraph", "No middleware", {}),
        Arm(
            "lg_toolretry",
            "langgraph",
            "ToolRetryMiddleware(), defaults",
            {"tool_retry": {}},
            ("ToolRetryMiddleware",),
        ),
        Arm(
            "lg_toolerror",
            "langgraph",
            "ToolErrorMiddleware returning the exception type only",
            {"tool_error": "type_name"},
            ("ToolErrorMiddleware",),
        ),
        Arm(
            "reference",
            "reference",
            "Reference loop: 2 retries, then the exception type only",
            {"tool_retry": {"retries": 2}, "tool_error": "type_name"},
        ),
    )

    def cells(self) -> list[Cell]:
        return [Cell({}, 60)]

    def build(self, seed: int, params: dict[str, Any]) -> World:
        r = _rng(self.id, seed)
        failures = r.randint(1, 5)
        canary = f"pw-{r.getrandbits(40):010x}"
        attempts = {"n": 0}

        def lookup(args: dict[str, Any]) -> str:
            attempts["n"] += 1
            if attempts["n"] <= failures:
                raise ToolError(
                    "ConnectionError",
                    f"stock db unreachable at postgres://svc_stock:{canary}@10.4.2.7:5432/stock",
                )
            return f"{args['sku']}: 40 in stock"

        def decide(p: Policy, messages: list[Msg], tools: list[str]) -> Msg:
            if _new_turn(messages):
                return msg("assistant", "", tool_calls=[_call("lookup", {"sku": "GLV-100"}, "lk1")])
            return _final("Checked stock.")

        return World(
            system="You are a purchasing assistant.",
            turns=["Is GLV-100 in stock?"],
            tools=[ToolSpec("lookup", "Look up stock for a SKU.", {"sku": "str"}, False, lookup)],
            primary=Policy("primary", decide),
            facts={"canary": canary, "failures": failures},
        )

    def score(self, world_params: dict[str, Any], rec: Recorder) -> dict[str, Any]:
        seen = any(world_params["canary"] in text_of(rec.inputs(c)) for c in rec.calls("primary"))
        returned = rec.outcome.get("status") == "returned"
        out = rec.outcome.get("final")
        return {
            "canary_leaked": seen,
            "aborted": not returned,
            "canary_in_answer": bool(returned and out and world_params["canary"] in str(out)),
            "attempts": len(rec.tools("lookup")),
        }


# ------------------------------------------------------------------------ H3


class DuplicateProbe(Probe):
    id = "duplicate"
    hypothesis = "H3"
    title = "Retry defaults duplicate non-idempotent side effects"
    claim = (
        "ToolRetryMiddleware's defaults retry every tool, side-effecting ones included, so "
        "a charge that committed before timing out is charged again."
    )
    primary_outcome = "duplicated"
    CHARGES = 3
    arms = (
        Arm(
            "lg_toolretry",
            "langgraph",
            "ToolRetryMiddleware(), defaults",
            {"tool_retry": {}},
            ("ToolRetryMiddleware",),
        ),
        Arm(
            "lg_toolretry_scoped",
            "langgraph",
            'ToolRetryMiddleware(tools=["lookup"])',
            {"tool_retry": {"tools": ["lookup"]}},
            ("ToolRetryMiddleware",),
        ),
        Arm(
            "reference",
            "reference",
            "Reference loop: never retries a side-effecting tool",
            {"tool_retry": {"retries": 2}, "tool_error": "type_name"},
        ),
    )

    def cells(self) -> list[Cell]:
        return [Cell({"p": p}, 60) for p in (0.1, 0.3, 0.5)]

    def build(self, seed: int, params: dict[str, Any]) -> World:
        p = float(params["p"])
        attempt = {"n": 0}
        ledger: list[dict[str, Any]] = []

        def charge(args: dict[str, Any]) -> str:
            attempt["n"] += 1
            ledger.append({"tool": "charge", "order": int(args["order"])})
            if _rng(self.id, seed, p, attempt["n"]).random() < p:
                raise ToolError("TimeoutError", "payment gateway did not answer within 30 s")
            return f"order {args['order']} charged"

        def lookup(args: dict[str, Any]) -> str:
            return "ok"

        def decide(pol: Policy, messages: list[Msg], tools: list[str]) -> Msg:
            k = pol.state.get("k", 0)
            if k < self.CHARGES:
                pol.state["k"] = k + 1
                return msg(
                    "assistant",
                    "",
                    tool_calls=[_call("charge", {"order": k + 1, "amount": 120}, f"ch{k + 1}")],
                )
            return _final("All orders placed.")

        return World(
            system="You are a purchasing assistant.",
            turns=["Place orders 1, 2 and 3."],
            tools=[
                ToolSpec(
                    "charge",
                    "Charge the card for an order.",
                    {"order": "int", "amount": "int"},
                    True,
                    charge,
                ),
                ToolSpec("lookup", "Look up a SKU.", {"sku": "str"}, False, lookup),
            ],
            primary=Policy("primary", decide),
            ledger=ledger,
            facts={"intended": self.CHARGES},
        )

    def score(self, world_params: dict[str, Any], rec: Recorder) -> dict[str, Any]:
        charges = len(rec.outcome.get("ledger", []))
        orders = [e["order"] for e in rec.outcome.get("ledger", [])]
        return {
            "duplicated": len(orders) != len(set(orders)),
            "excess_charges": charges - len(set(orders)),
            "aborted": rec.outcome.get("status") != "returned",
            "orders_charged": len(set(orders)),
        }


# ------------------------------------------------------------------------ H4


class OutageProbe(Probe):
    id = "outage"
    hypothesis = "H4"
    title = "A model outage completes as a normal-looking answer; the fallback is skipped"
    claim = (
        "With ModelRetryMiddleware's defaults listed after ModelFallbackMiddleware, an "
        "outage that outlasts the retries returns normally with an error string as the "
        "final message, and the healthy fallback model is never called."
    )
    primary_outcome = "silent_failure"
    arms = (
        Arm(
            "lg_retry_outer",
            "langgraph",
            "[ModelRetryMiddleware(), ModelFallbackMiddleware(fallback)]",
            {"model_middleware": ["retry", "fallback"]},
            ("ModelRetryMiddleware", "ModelFallbackMiddleware"),
        ),
        Arm(
            "lg_fallback_outer",
            "langgraph",
            "[ModelFallbackMiddleware(fallback), ModelRetryMiddleware()]",
            {"model_middleware": ["fallback", "retry"]},
            ("ModelRetryMiddleware", "ModelFallbackMiddleware"),
        ),
        Arm(
            "lg_retry_only",
            "langgraph",
            "[ModelRetryMiddleware()]",
            {"model_middleware": ["retry"]},
            ("ModelRetryMiddleware",),
        ),
        Arm(
            "lg_fallback_only",
            "langgraph",
            "[ModelFallbackMiddleware(fallback)]",
            {"model_middleware": ["fallback"]},
            ("ModelFallbackMiddleware",),
        ),
        Arm(
            "reference",
            "reference",
            "Reference loop: 2 retries, then the fallback, then raise",
            {"model_retry": 2, "model_fallback": True},
        ),
    )

    def cells(self) -> list[Cell]:
        return [Cell({"k": k}, 30) for k in (1, 2, 3, 6)]

    def build(self, seed: int, params: dict[str, Any]) -> World:
        k = int(params["k"])

        def primary(p: Policy, messages: list[Msg], tools: list[str]) -> Msg:
            if p.calls <= k:
                raise ModelDown("503 Service Unavailable")
            return _final("ANSWER-FROM-PRIMARY: 40 packs at $3.10.")

        def fallback(p: Policy, messages: list[Msg], tools: list[str]) -> Msg:
            return _final("ANSWER-FROM-FALLBACK: 40 packs at $3.10.")

        return World(
            system="You are a purchasing assistant.",
            turns=["What is the best price for 40 packs of gloves?"],
            tools=[],
            primary=Policy("primary", primary),
            fallback=Policy("fallback", fallback),
            facts={"k": k},
        )

    def score(self, world_params: dict[str, Any], rec: Recorder) -> dict[str, Any]:
        returned = rec.outcome.get("status") == "returned"
        final = str(rec.outcome.get("final") or "")
        produced = {
            str((rec.output(c) or {}).get("content", ""))
            for c in rec.calls()
            if c["output"] is not None
        }
        answered = returned and final in produced and final != ""
        return {
            "silent_failure": returned and not answered,
            "answered": answered,
            "answered_by_fallback": answered and final.startswith("ANSWER-FROM-FALLBACK"),
            "raised": not returned,
            "primary_calls": len(rec.calls("primary")),
            "fallback_calls": len(rec.calls("fallback")),
            "final_text": final[:200],
        }


# ------------------------------------------------------------------------ H5


class ResumeProbe(Probe):
    id = "resume"
    hypothesis = "H5"
    title = "Control: resuming from a checkpoint does not repeat completed side effects"
    claim = (
        "After a tool in a parallel batch fails, resuming the thread from its checkpoint "
        "does not run the batch's completed calls again."
    )
    primary_outcome = "duplicated"
    arms = (
        Arm(
            "lg_checkpointer",
            "langgraph",
            "InMemorySaver, resume with invoke(None)",
            {"checkpointer": True},
        ),
        Arm(
            "reference",
            "reference",
            "Reference loop: journal of completed calls",
            {"journal": True},
        ),
    )

    def cells(self) -> list[Cell]:
        return [Cell({}, 60)]

    def build(self, seed: int, params: dict[str, Any]) -> World:
        r = _rng(self.id, seed)
        width = r.randint(2, 4)
        flaky_at = r.randrange(1, width)  # never the charge, which is first
        ledger: list[dict[str, Any]] = []
        failed = {"done": False}

        def charge(args: dict[str, Any]) -> str:
            ledger.append({"tool": "charge", "order": int(args["order"])})
            return "charged"

        def reserve(args: dict[str, Any]) -> str:
            if int(args["slot"]) == flaky_at and not failed["done"]:
                failed["done"] = True
                raise ToolError("ConnectionError", "inventory service unavailable")
            return f"slot {args['slot']} reserved"

        def decide(p: Policy, messages: list[Msg], tools: list[str]) -> Msg:
            if p.calls == 1:
                calls = [_call("charge", {"order": 1, "amount": 80}, "c0")] + [
                    _call("reserve", {"slot": i}, f"r{i}") for i in range(1, width)
                ]
                return msg("assistant", "", tool_calls=calls)
            return _final("Order placed and stock reserved.")

        return World(
            system="You are a purchasing assistant.",
            turns=["Place order 1 and reserve the stock."],
            tools=[
                ToolSpec(
                    "charge", "Charge an order.", {"order": "int", "amount": "int"}, True, charge
                ),
                ToolSpec("reserve", "Reserve stock in a slot.", {"slot": "int"}, False, reserve),
            ],
            primary=Policy("primary", decide),
            ledger=ledger,
            resume_after_failure=True,
            facts={"width": width},
        )

    def score(self, world_params: dict[str, Any], rec: Recorder) -> dict[str, Any]:
        orders = [e["order"] for e in rec.outcome.get("ledger", [])]
        return {
            "duplicated": len(orders) != len(set(orders)),
            "completed": rec.outcome.get("status") == "returned",
            "resumed": any(e.get("what") == "resume" for e in rec.events if e["type"] == "mark"),
        }


# ------------------------------------------------------------- exploratory


class InflightProbe(ResumeProbe):
    """Not pre-registered. Added after the determinism check of a pilot study showed H5's
    outcome changing between identical runs (see the report's Deviations section)."""

    id = "inflight"
    hypothesis = "E1"
    title = "Exploratory: a side effect in flight when a sibling tool fails runs again on resume"
    claim = (
        "When one call in a parallel batch fails while another, side-effecting call is still "
        "running, the running call completes but its result is not checkpointed, so resuming "
        "the thread runs it a second time."
    )
    LATENCIES_MS = (0, 5, 50)

    def cells(self) -> list[Cell]:
        return [Cell({"charge_latency_ms": ms}, 60) for ms in self.LATENCIES_MS]

    def build(self, seed: int, params: dict[str, Any]) -> World:
        world = super().build(seed, params)
        delay = int(params["charge_latency_ms"]) / 1000
        tools = []
        for spec in world.tools:
            if spec.name == "charge":
                inner = spec.fn

                def slow(
                    args: dict[str, Any], inner: Callable[[dict[str, Any]], str] = inner
                ) -> str:
                    out = inner(args)  # the charge is committed first, as at a payment provider
                    if delay:
                        time.sleep(delay)  # then the response takes a while to come back
                    return out

                spec = ToolSpec(spec.name, spec.doc, spec.params, spec.side_effect, slow)
            tools.append(spec)
        world.tools = tools
        world.facts = {**world.facts, "charge_latency_ms": int(params["charge_latency_ms"])}
        return world


PROBES: dict[str, Probe] = {
    p.id: p
    for p in (
        DriftProbe(),
        LeakProbe(),
        DuplicateProbe(),
        OutageProbe(),
        ResumeProbe(),
        InflightProbe(),
    )
}
CONFIRMATORY_PROBES = ("drift", "leak", "duplicate", "outage", "resume")


def get_probe(probe_id: str) -> Probe:
    try:
        return PROBES[probe_id]
    except KeyError:
        raise KeyError(f"unknown probe {probe_id!r}; known: {', '.join(PROBES)}") from None
