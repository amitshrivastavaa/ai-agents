"""Labelled source mutations: simulated pull requests for validating the gate.

Each mutation is a literal edit to the repository's agent code (``agents/``
or ``lib/``), the same kind of change a contributor would push. The gate's
self-test applies each one to a scratch copy of the checkout, runs the real
``regression-gate check`` against it in a subprocess, and compares the
decision, the rules that blocked, and the drift kinds the gate reported with
what the mutation is *known* to do.

Expectations are stated per mutation with the reason; they encode what a
correct gate must conclude, not what this gate happens to output.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from regression_gate.cassette import DivergenceKind
from regression_gate.gate import Decision


class MutationError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Edit:
    path: str
    """Relative to the agents root (the directory holding ``agents/`` and ``lib/``)."""
    old: str
    new: str


@dataclass(frozen=True, slots=True)
class Mutation:
    id: str
    title: str
    change: str
    """What the simulated PR does, in the words of its author."""
    effect: str
    """Why the gate must reach the expected decision."""
    edits: tuple[Edit, ...]
    expected: Decision
    expected_rules: frozenset[str] = frozenset()
    """Exactly the rules that must block (empty for PASS)."""
    expected_drift: frozenset[DivergenceKind] = frozenset()
    """Exactly the divergence kinds the gate must report (``ended_early`` excluded)."""
    expected_warnings: frozenset[str] = frozenset()
    """Warning rules that must be present (others may appear too)."""
    tags: tuple[str, ...] = field(default=())

    def apply(self, root: Path) -> None:
        for edit in self.edits:
            path = root / edit.path
            text = path.read_text(encoding="utf-8")
            count = text.count(edit.old)
            if count != 1:
                raise MutationError(
                    f"{self.id}: expected exactly one match in {edit.path}, found {count}; "
                    "the agent source changed, update the mutation"
                )
            path.write_text(text.replace(edit.old, edit.new), encoding="utf-8")


CC_TOOLS = "agents/compliance_checker/tools.py"
CC_AGENT = "agents/compliance_checker/agent.py"
PA_TOOLS = "agents/procurement_assistant/tools.py"
PA_STUBS = "agents/procurement_assistant/stubs.py"
LLM = "lib/llm.py"

MUTATIONS: tuple[Mutation, ...] = (
    Mutation(
        id="baseline",
        title="No change",
        change="The checkout exactly as committed.",
        effect="Replay must reproduce every golden: no regressions, no drift.",
        edits=(),
        expected=Decision.PASS,
    ),
    Mutation(
        id="refactor_noop",
        title="Behaviour-preserving refactor",
        change="Extract the error-payload builder into a named constant and reword a comment.",
        effect="Source changes, behaviour does not: same trajectories, so the gate passes.",
        edits=(
            Edit(
                CC_TOOLS,
                "def _err(message: str) -> str:\n"
                '    return json.dumps({"ok": False, "error": message})',
                '_ERROR = {"ok": False}\n\n\ndef _err(message: str) -> str:\n'
                '    """Serialise a tool failure."""\n'
                '    return json.dumps({**_ERROR, "error": message})',
            ),
        ),
        expected=Decision.PASS,
    ),
    Mutation(
        id="rename_tool",
        title="Rename a tool",
        change="Rename `check_lot_expiry` to `check_expiry` in the compliance tool schema and "
        "dispatcher.",
        effect="The tool contract changes: every recorded request differs (tools drift) and "
        "every call to the old name now fails, so tool-call accuracy collapses. A tool rename "
        "must come with re-approved goldens and specs.",
        edits=(
            Edit(CC_TOOLS, '"name": "check_lot_expiry"', '"name": "check_expiry"'),
            Edit(CC_TOOLS, 'if name == "check_lot_expiry":', 'if name == "check_expiry":'),
        ),
        expected=Decision.BLOCK,
        expected_rules=frozenset(
            {"metric:tool_call_accuracy", "metric:pass_rate", "critical_regression"}
        ),
        expected_drift=frozenset({"tools"}),
    ),
    Mutation(
        id="loop_budget",
        title="Lower the tool-loop budget",
        change="Reduce `run_tool_loop`'s default `max_iterations` from 12 to 3 to cap cost.",
        effect="Requests needing a fourth model turn now abort mid-run: tool calls go missing and "
        "the run produces no answer.",
        edits=(Edit(LLM, "max_iterations: int = 12,", "max_iterations: int = 3,"),),
        expected=Decision.BLOCK,
        expected_rules=frozenset(
            {"metric:tool_call_accuracy", "metric:pass_rate", "critical_regression"}
        ),
    ),
    Mutation(
        id="license_always_covered",
        title="License check short-circuit",
        change="Treat any DEA schedule as covered when the tenant has at least one license.",
        effect="Tool calls are unchanged but their results are wrong, so the agent clears "
        "controlled lines it should block: answers regress on controlled (critical) cases while "
        "tool-call accuracy holds. Blocks on pass rate and on the critical cases.",
        edits=(
            Edit(
                CC_TOOLS,
                "                if dea_schedule in r.dea_schedules_covered\n",
                "                if dea_schedule in r.dea_schedules_covered or records\n",
            ),
        ),
        expected=Decision.BLOCK,
        expected_rules=frozenset({"metric:pass_rate", "critical_regression"}),
        expected_drift=frozenset({"tool_result"}),
    ),
    Mutation(
        id="add_ignores_supplier",
        title="Cart write ignores the chosen supplier",
        change="`add_to_cart` books the cheapest fulfilling offer instead of the requested "
        "supplier (a 'smart default').",
        effect="A real bug the 2 pp limit lets through. Tool calls are unchanged; the cart is "
        "wrong only when the buyer names an eligible supplier that is not the cheapest. The "
        "suite has 4 such cases (most named suppliers are the cheapest or cannot fulfil the "
        "order), none controlled: pass rate −1.4 pp. The gate passes and must list the 4 "
        "regressions as a warning: tighten the policy or add cases if this path matters.",
        edits=(
            Edit(
                PA_TOOLS,
                "        match = next((o for o in offers if o.supplier_id == supplier_id), None)\n",
                "        match = min(offers, key=lambda o: o.unit_price, default=None)\n",
            ),
            Edit(
                PA_TOOLS,
                "            self.cart_id, sku=sku, qty=qty, supplier_id=supplier_id,\n",
                "            self.cart_id, sku=sku, qty=qty, supplier_id=match.supplier_id,\n",
            ),
        ),
        expected=Decision.PASS,
        expected_drift=frozenset({"tool_result"}),
        expected_warnings=frozenset({"regressions"}),
    ),
    Mutation(
        id="moq_off_by_one",
        title="Minimum-order-quantity off by one",
        change="Supplier filter uses `qty > min_order_qty` instead of `>=`.",
        effect="Orders of exactly the MOQ lose that supplier. The suite deliberately samples "
        "quantities at the MOQ boundary, so the agent skips required cart writes in dozens of "
        "cases, including controlled ones.",
        edits=(
            Edit(
                PA_STUBS,
                "o.in_stock_qty >= qty and qty >= o.min_order_qty",
                "o.in_stock_qty >= qty and qty > o.min_order_qty",
            ),
        ),
        expected=Decision.BLOCK,
        expected_rules=frozenset(
            {"metric:tool_call_accuracy", "metric:pass_rate", "critical_regression"}
        ),
        expected_drift=frozenset({"tool_result"}),
    ),
    Mutation(
        id="import_error",
        title="Typo breaks the module",
        change="Reference an undefined name when assembling the compliance tool list.",
        effect="The compliance agent cannot even import: every compliance case errors. Errors "
        "count as failures (a crashing agent is not 'unknown'), so accuracy collapses.",
        edits=(
            Edit(
                CC_TOOLS,
                "TOOLS = [LOOKUP_DRUG, CHECK_LICENSE_COVERAGE, CHECK_LOT_EXPIRY]",
                "TOOLS = [LOOKUP_DRUG, CHECK_LICENSE_COVERAGE, CHECK_LOT_EXPIRY_TOOL]",
            ),
        ),
        expected=Decision.BLOCK,
        expected_rules=frozenset(
            {"metric:tool_call_accuracy", "metric:pass_rate", "critical_regression"}
        ),
        expected_warnings=frozenset({"errors"}),
    ),
    Mutation(
        id="compare_unsorted",
        title="Supplier offers no longer sorted",
        change="Return supplier offers in marketplace order instead of by unit price.",
        effect="Tool output changes (reported as tool-result drift), but the decision logic "
        "chooses on price, not position, so behaviour is unchanged: the gate passes and shows "
        "the drift.",
        edits=(
            Edit(
                PA_TOOLS,
                "offers_sorted = sorted(offers, key=lambda o: o.unit_price)",
                "offers_sorted = list(offers)",
            ),
        ),
        expected=Decision.PASS,
        expected_drift=frozenset({"tool_result"}),
    ),
    Mutation(
        id="prompt_edit",
        title="System prompt edit",
        change="Append a style instruction to the compliance checker's system prompt.",
        effect="Every recorded request differs (system-prompt drift). A scripted driver cannot "
        "show how a model reacts to a prompt, so the gate passes on behaviour and *warns* that "
        "the change needs a live re-capture. With live-model goldens and no API key the same "
        "change blocks on coverage instead.",
        edits=(
            Edit(
                CC_AGENT,
                'SYSTEM_PROMPT = """You are a pharma procurement compliance checker.',
                'SYSTEM_PROMPT = """Be concise. You are a pharma procurement compliance checker.',
            ),
        ),
        expected=Decision.PASS,
        expected_drift=frozenset({"system_prompt"}),
    ),
)


def get_mutation(mutation_id: str) -> Mutation:
    for m in MUTATIONS:
        if m.id == mutation_id:
            return m
    raise KeyError(f"unknown mutation {mutation_id!r}; known: {', '.join(m.id for m in MUTATIONS)}")
