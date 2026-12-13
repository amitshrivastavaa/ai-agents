"""Reference agents for validating harnesses — never for reporting quality.

* :class:`OracleAgent` returns the expected answer. Running it must yield a
  100% pass rate; anything less is a grader or dataset bug.
* :class:`NoisyOracleAgent` corrupts a seeded fraction of answers. It gives
  harness tests (CIs, slice reports, regression gates) a known ground truth.
"""

from __future__ import annotations

from typing import Any

from evalkit.hashing import rng
from evalkit.schemas.case import AnswerType, EvalCase
from evalkit.schemas.trajectory import AgentIdentity, Trajectory
from evalkit.sut.protocol import RunContext
from evalkit.sut.recorder import TrajectoryRecorder


def corrupt_answer(case: EvalCase) -> Any:
    """A deterministic, definitely-wrong answer of the right shape."""
    a = case.expected.answer
    t = case.expected.answer_type
    if t is AnswerType.NUMERIC:
        return float(a) + 10.0 * max(1.0, case.expected.tolerance or 0.0) + 1.0
    if t is AnswerType.CHOICE:
        others = [c for c in case.context.get("choices", []) if c != a]
        return others[0] if others else f"not-{a}"
    if t is AnswerType.SET:
        return [*list(a)[1:], "__wrong__"]
    if t is AnswerType.STRUCTURED:
        return {k: "__wrong__" for k in a}
    return f"{a}__wrong__"


class OracleAgent:
    def __init__(self, name: str = "oracle", version: str = "1.0.0") -> None:
        self._identity = AgentIdentity(name=name, version=version)

    @property
    def identity(self) -> AgentIdentity:
        return self._identity

    def answer(self, case: EvalCase, ctx: RunContext) -> Any:
        return case.expected.answer

    async def run(self, case: EvalCase, ctx: RunContext) -> Trajectory:
        rec = TrajectoryRecorder(
            trajectory_id=f"{ctx.run_id}:{case.id}", case_id=case.id, agent=self._identity
        )
        rec.message("user", case.input)
        out = self.answer(case, ctx)
        rec.message("assistant", repr(out))
        return rec.finish(out)


class NoisyOracleAgent(OracleAgent):
    def __init__(
        self, error_rate: float, *, name: str = "noisy-oracle", version: str = "1.0.0"
    ) -> None:
        if not 0.0 <= error_rate <= 1.0:
            raise ValueError("error_rate must be in [0, 1]")
        super().__init__(name=f"{name}-{error_rate:g}", version=version)
        self.error_rate = error_rate

    def answer(self, case: EvalCase, ctx: RunContext) -> Any:
        if rng(ctx.seed, "noisy-oracle", case.id).random() < self.error_rate:
            return corrupt_answer(case)
        return case.expected.answer
