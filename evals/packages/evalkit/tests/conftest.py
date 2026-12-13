from __future__ import annotations

import pytest

from evalkit.schemas import (
    AgentIdentity,
    AnswerType,
    EvalCase,
    Expected,
    Provenance,
    Strata,
)


@pytest.fixture
def agent() -> AgentIdentity:
    return AgentIdentity(name="ref-agent", version="1.0.0", model="fake-large")


def make_case(case_id: str = "case-001", category: str = "compliance") -> EvalCase:
    return EvalCase(
        id=case_id,
        input="Is SKU-42 orderable for tenant t_acme?",
        expected=Expected(answer_type=AnswerType.CHOICE, answer="block"),
        strata=Strata(category=category, tags=("dea", "controlled", "dea")),
        provenance=Provenance(source="synthetic:test"),
    )


@pytest.fixture
def case() -> EvalCase:
    return make_case()
