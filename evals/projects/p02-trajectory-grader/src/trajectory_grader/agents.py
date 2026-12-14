"""Agent specs → agents under test.

``scripted:reference``     the reference policy for each pack (must pass every case);
``scripted:<fault-id>``    a fault-injecting policy (see :mod:`trajectory_grader.faults`);
``model:<model-id>``       the real agents driven by a live model (needs ANTHROPIC_API_KEY).

A spec drives *both* repository agents; :class:`RoutedAgent` sends each case
to the adapter for its pack, so one run can cover the whole suite.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from evalkit.config import get_settings
from evalkit.hashing import stable_hash
from evalkit.schemas.case import EvalCase
from evalkit.schemas.trajectory import AgentIdentity, Trajectory
from evalkit.sut.protocol import RunContext
from evalkit.sut.repo_agents.compliance_checker import (
    ComplianceCheckerAgent,
    ReferenceCompliancePolicy,
)
from evalkit.sut.repo_agents.procurement_assistant import (
    ProcurementAssistantAgent,
    ReferenceProcurementPolicy,
)
from evalkit.sut.scripted import Policy, ScriptedClient
from trajectory_grader.faults import REFERENCE_ID, Fault, get_fault
from trajectory_grader.packs import compliance, procurement

_SPEC_RE = re.compile(r"^(scripted:[a-z0-9_.\-]+|model:[A-Za-z0-9._\-]+)$")


class AgentSpecError(ValueError):
    pass


def _scripted(policy: Callable[[], Policy]) -> Callable[[], Any]:
    return lambda: ScriptedClient(policy())


def _live_client_factory() -> Callable[[], Any]:
    key = get_settings().anthropic_api_key
    if key is None:
        raise AgentSpecError(
            "model:<id> agents call the Anthropic API: set ANTHROPIC_API_KEY, or use a "
            "scripted:<policy> agent to run offline"
        )
    import anthropic

    secret = key.get_secret_value()
    return lambda: anthropic.Anthropic(api_key=secret, max_retries=4)


class RoutedAgent:
    """One :class:`AgentUnderTest` over both packs: dispatches each case to its agent."""

    def __init__(self, spec: str) -> None:
        if not _SPEC_RE.match(spec):
            raise AgentSpecError(
                f"invalid agent spec {spec!r}; expected scripted:reference, "
                "scripted:<fault-id> or model:<model-id>"
            )
        self.spec = spec
        kind, _, name = spec.partition(":")
        self.fault: Fault | None = None
        if kind == "scripted":
            if name == REFERENCE_ID:
                cc_client = _scripted(ReferenceCompliancePolicy)
                pa_client = _scripted(ReferenceProcurementPolicy)
            else:
                try:
                    self.fault = get_fault(name)
                except KeyError as exc:
                    raise AgentSpecError(str(exc)) from exc
                cc_client = pa_client = _scripted(self.fault.policy)
            model = label = spec
        else:
            cc_client = pa_client = _live_client_factory()
            model, label = name, name
        self._agents: dict[str, ComplianceCheckerAgent | ProcurementAssistantAgent] = {
            compliance.PACK: ComplianceCheckerAgent(cc_client, model=model, label=label),
            procurement.PACK: ProcurementAssistantAgent(pa_client, model=model, label=label),
        }
        versions = {k: a.identity.version for k, a in self._agents.items()}
        self._identity = AgentIdentity(
            name="repo-agents",
            version=f"src-{stable_hash(versions, length=12)}",
            model=label,
            prompt_version=stable_hash(
                {k: a.identity.prompt_version for k, a in self._agents.items()}, length=12
            ),
        )

    @property
    def is_live(self) -> bool:
        return self.spec.startswith("model:")

    @property
    def identity(self) -> AgentIdentity:
        return self._identity

    def agent_versions(self) -> dict[str, str]:
        return {k: a.identity.version for k, a in self._agents.items()}

    def applies(self, case: EvalCase) -> bool:
        return self.fault is None or self.fault.applies(case)

    async def run(self, case: EvalCase, ctx: RunContext) -> Trajectory:
        try:
            agent = self._agents[case.strata.category]
        except KeyError as exc:
            raise AgentSpecError(f"no agent for pack {case.strata.category!r}") from exc
        return await agent.run(case, ctx)
