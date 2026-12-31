"""Gate policy: which metric drops block a merge, and what else does.

The policy is a reviewed file in the repository (``gate.toml``) so changing
the gate is itself a visible change in a pull request. Defaults:

* **tool-call accuracy** may not drop by more than 2 percentage points;
* **pass rate** (path, state *and* answer) may not drop by more than 2 pp;
* any regression on a *critical* case (tagged ``controlled``: DEA-scheduled
  substances) blocks on its own, however small the aggregate change;
* every golden case must be replayable (no silent coverage loss);
* answer and state accuracy drops beyond 2 pp warn.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from evalkit.schemas import Contract
from evalkit.schemas.grade import Severity
from regression_gate.cassette import DivergenceKind

MetricName = Literal[
    "tool_call_accuracy",
    "pass_rate",
    "answer_accuracy",
    "state_accuracy",
    "step_recall",
    "step_precision",
]

BINARY_METRICS: frozenset[str] = frozenset(
    {"tool_call_accuracy", "pass_rate", "answer_accuracy", "state_accuracy"}
)

METRIC_LABELS: dict[str, str] = {
    "tool_call_accuracy": "Tool-call accuracy",
    "pass_rate": "Pass rate",
    "answer_accuracy": "Answer accuracy",
    "state_accuracy": "End-state accuracy",
    "step_recall": "Step recall",
    "step_precision": "Step precision",
}

PACKAGED_POLICY = Path(__file__).resolve().parent / "gate.toml"


class MetricRule(Contract):
    metric: MetricName
    max_drop: float = Field(ge=0.0, le=1.0)
    """Largest tolerated drop, as a fraction (0.02 = 2 percentage points)."""
    action: Literal["block", "warn"] = "block"


class GatePolicy(Contract):
    rules: tuple[MetricRule, ...] = (
        MetricRule(metric="tool_call_accuracy", max_drop=0.02),
        MetricRule(metric="pass_rate", max_drop=0.02),
        MetricRule(metric="answer_accuracy", max_drop=0.02, action="warn"),
        MetricRule(metric="state_accuracy", max_drop=0.02, action="warn"),
    )
    strict: bool = False
    """Grade with strict mode (MAJOR findings fail a case, not only CRITICAL)."""
    tool_call_codes: tuple[str, ...] = ("tool.", "budget.", "trajectory.", "agent.")
    """Finding-code prefixes that make a case's tool calls incorrect."""
    tool_call_min_severity: Severity = Severity.MAJOR
    require_significance: bool = False
    """Also require a one-sided paired test below ``alpha`` before a drop blocks."""
    alpha: float = Field(default=0.05, gt=0.0, lt=1.0)
    critical_tags: tuple[str, ...] = ("controlled",)
    block_on_critical_regression: bool = True
    max_unreplayable: float = Field(default=0.0, ge=0.0, le=1.0)
    """Fraction of golden cases that may be unreplayable before the gate blocks."""
    block_on_drift: tuple[DivergenceKind, ...] = ()
    """Divergence kinds that block on their own (e.g. ``system_prompt``)."""
    block_on_flaky: bool = False
    min_paired: int = Field(default=20, ge=1)
    """Fewer comparable cases than this and the gate cannot decide: it blocks."""
    bootstrap_resamples: int = Field(default=10_000, ge=1_000)
    seed: int = 20_260_601

    @model_validator(mode="after")
    def _unique_rules(self) -> GatePolicy:
        metrics = [r.metric for r in self.rules]
        dupes = sorted({m for m in metrics if metrics.count(m) > 1})
        if dupes:
            raise ValueError(f"duplicate rules for {dupes}")
        if not self.rules:
            raise ValueError("a gate policy needs at least one metric rule")
        return self

    def with_overrides(
        self, *, threshold: float | None = None, strict: bool | None = None
    ) -> GatePolicy:
        """A copy with the tool-call accuracy limit (as a blocking rule) and/or strictness set.

        Goes through full validation, exactly like a policy file.
        """
        data = self.model_dump(mode="json")
        if threshold is not None:
            rules = [r for r in data["rules"] if r["metric"] != "tool_call_accuracy"]
            rules.insert(
                0, {"metric": "tool_call_accuracy", "max_drop": threshold, "action": "block"}
            )
            data["rules"] = rules
        if strict is not None:
            data["strict"] = strict
        return GatePolicy.model_validate(data)

    def is_critical(self, tags: tuple[str, ...]) -> bool:
        return any(t in self.critical_tags for t in tags)

    @classmethod
    def from_toml(cls, path: Path) -> GatePolicy:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        gate = data.get("gate")
        if not isinstance(gate, dict):
            raise ValueError(f"{path}: expected a [gate] table")
        return cls.model_validate(gate)


def load_policy(path: Path | None = None) -> GatePolicy:
    return GatePolicy.from_toml(path or PACKAGED_POLICY)
