"""The repository-agent adapters run the real agent code under a scripted brain."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from evalkit.config import get_settings
from evalkit.schemas import AnswerType, EvalCase, Expected, Provenance, Strata
from evalkit.sut.protocol import RunContext
from evalkit.sut.repo_agents import AgentsNotFoundError, _loader, agents_root, import_agent_module
from evalkit.sut.repo_agents.compliance_checker import (
    ComplianceCheckerAgent,
    ReferenceCompliancePolicy,
    canonical_finding,
    normalize_report,
    overall_status,
)
from evalkit.sut.repo_agents.procurement_assistant import (
    ProcurementAssistantAgent,
    ReferenceProcurementPolicy,
    RequestItem,
    format_request,
    parse_request,
    stated_total,
)
from evalkit.sut.scripted import Decision, ScriptedClient, ToolUse, Transcript

CTX = RunContext(run_id="t", seed=0)


def _case(context: dict[str, Any], text: str = "review") -> EvalCase:
    return EvalCase(
        id="repo.agent.case",
        input=text,
        context=context,
        expected=Expected(answer_type=AnswerType.STRUCTURED, answer={"x": 1}),
        strata=Strata(category="compliance"),
        provenance=Provenance(source="test"),
    )


CART_CONTEXT = {
    "tenant": {
        "tenant_id": "t_acme",
        "license_ids": ["lic_dea_basic", "lic_state_acme"],
        "formulary_id": "form_default",
    },
    "cart": {
        "cart_id": "c1",
        "tenant_id": "t_acme",
        "lines": [
            {"sku": "SKU-OXYC-5-100", "qty": 4, "supplier_id": "s", "unit_price": 22.1},
            {"sku": "SKU-INS-LANT-10", "qty": 1, "supplier_id": "s", "unit_price": 98.5},
            {"sku": "SKU-NOPE-1", "qty": 1, "supplier_id": "s", "unit_price": 1.0},
        ],
    },
    "_hidden": "never shown to the agent",
}


def _compliance(policy: Any = ReferenceCompliancePolicy) -> ComplianceCheckerAgent:
    return ComplianceCheckerAgent(lambda: ScriptedClient(policy()), model="scripted")


class TestLoader:
    def test_finds_this_repository(self) -> None:
        root = agents_root()
        assert (root / "agents" / "compliance_checker" / "agent.py").is_file()

    def test_rejects_non_agent_modules(self) -> None:
        with pytest.raises(ValueError, match="not a repository agent module"):
            import_agent_module("os.path")

    def test_bad_configured_root(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("EVALKIT_AGENTS_ROOT", str(tmp_path))
        get_settings.cache_clear()
        _loader.agents_root.cache_clear()
        try:
            with pytest.raises(AgentsNotFoundError, match="does not contain"):
                agents_root()
        finally:
            monkeypatch.delenv("EVALKIT_AGENTS_ROOT")
            get_settings.cache_clear()
            _loader.agents_root.cache_clear()


class TestComplianceAdapter:
    def test_reference_policy_produces_rule_exact_report(self) -> None:
        traj = asyncio.run(_compliance().run(_case(CART_CONTEXT), CTX))
        assert traj.final_output == {
            "overall_status": "block",
            "findings": sorted(
                [
                    "BLOCKER:controlled-substance-license:0",
                    "WARNING:formulary-not-approved:0",
                    "WARNING:expiry-90-days:1",
                    "INFO:cold-chain-required:1",
                    "BLOCKER:unknown-drug:2",
                ]
            ),
        }
        names = [c.tool_name for c in traj.tool_calls]
        assert names.count("lookup_drug") == 3
        assert {
            c.arguments.get("dea_schedule")
            for c in traj.tool_calls
            if c.tool_name == "check_license_coverage"
        } == {None, "II"}
        assert "_hidden" not in traj.steps[0].content  # type: ignore[union-attr]
        assert traj.agent.version.startswith("src-")

    def test_matches_the_agents_own_check_function(self) -> None:
        """Drift guard: the adapter must reproduce agents.compliance_checker.agent.check()."""
        agent_mod = import_agent_module("agents.compliance_checker.agent")
        schema = import_agent_module("agents.compliance_checker.schema")
        tenant_mod = import_agent_module("lib.tenant")
        t = CART_CONTEXT["tenant"]
        direct_client = ScriptedClient(ReferenceCompliancePolicy())
        report = agent_mod.check(
            direct_client,
            model="scripted",
            tenant=tenant_mod.TenantContext(
                tenant_id=t["tenant_id"],
                license_ids=tuple(t["license_ids"]),
                formulary_id=t["formulary_id"],
            ),
            cart=schema.CartForReview.model_validate(CART_CONTEXT["cart"]),
        )
        adapter_client = ScriptedClient(ReferenceCompliancePolicy())
        adapter = ComplianceCheckerAgent(lambda: adapter_client, model="scripted")
        traj = asyncio.run(adapter.run(_case(CART_CONTEXT), CTX))
        assert traj.final_output == normalize_report(report.model_dump(mode="json"))
        # Same requests (model, system, tools, output config) and same conversation.
        assert adapter_client.requests == direct_client.requests

    def test_invalid_output_is_recorded_not_raised(self) -> None:
        class Garbage:
            name = "garbage"

            def decide(self, transcript: Transcript) -> Decision:
                return Decision.reply("not json")

        traj = asyncio.run(_compliance(Garbage).run(_case(CART_CONTEXT), CTX))
        assert traj.final_output is None
        assert any(s.kind.value == "error" for s in traj.steps)

    def test_endless_tool_loop_aborts(self) -> None:
        class Loop:
            name = "loop"

            def decide(self, transcript: Transcript) -> Decision:
                return Decision.call(ToolUse("lookup_drug", {"sku_or_ndc": "SKU-OXYC-5-100"}))

        traj = asyncio.run(_compliance(Loop).run(_case(CART_CONTEXT), CTX))
        assert traj.aborted
        assert "exceeded" in (traj.abort_reason or "")

    def test_tool_overrides_are_honoured(self) -> None:
        def outage(name: str, args: dict[str, Any], call_next: Any) -> str:
            return json.dumps({"ok": False, "error": "503 service unavailable"})

        ctx = RunContext(run_id="t", seed=0, tool_overrides={"check_lot_expiry": outage})
        traj = asyncio.run(_compliance().run(_case(CART_CONTEXT), ctx))
        expiry = [r for r in traj.tool_results if r.tool_name == "check_lot_expiry"]
        assert expiry
        assert all(r.is_error for r in expiry)

    def test_canonical_helpers(self) -> None:
        assert canonical_finding("blocker", "x", None) == "BLOCKER:x:*"
        assert overall_status(["WARNING:a:0", "INFO:b:1"]) == "warn"
        assert overall_status(["INFO:b:1"]) == "pass"
        assert overall_status([]) == "pass"


PROC_CONTEXT = {
    "tenant": {"tenant_id": "t_acme", "formulary_id": "form_acute_care"},
    "cart_id": "k1",
}


class TestProcurementAdapter:
    def test_records_cart_writes_and_final_state(self) -> None:
        request = format_request(
            [RequestItem(500, "Metformin HCl 500 mg"), RequestItem(4, "Oxycodone HCl 5 mg")]
        )
        agent = ProcurementAssistantAgent(
            lambda: ScriptedClient(ReferenceProcurementPolicy()), model="scripted"
        )
        traj = asyncio.run(agent.run(_case(PROC_CONTEXT, request), CTX))
        muts = traj.mutations
        assert [m.resource for m in muts] == ["cart/k1", "cart/k1"]
        assert muts[0].before["lines"] == []
        assert len(muts[1].after["lines"]) == 2
        assert traj.final_state["cart/k1"]["total"] == pytest.approx(2310.0 + 88.4)
        assert traj.final_output["cart_total"] == pytest.approx(2398.4)
        assert "Schedule II" in traj.final_output["reply"]

    def test_matches_the_agents_own_run_once(self, capsys: pytest.CaptureFixture[str]) -> None:
        """Drift guard: same tool sequence and cart as agents.procurement_assistant.run_once()."""
        agent_mod = import_agent_module("agents.procurement_assistant.agent")
        tenant_mod = import_agent_module("lib.tenant")
        request = format_request([RequestItem(12, "Metformin HCl 500 mg")])
        tenant = tenant_mod.TenantContext(tenant_id="t_acme", formulary_id="form_acute_care")
        direct_client = ScriptedClient(ReferenceProcurementPolicy())
        _, tools = agent_mod.run_once(
            direct_client, model="scripted", tenant=tenant, user_message=request, cart_id="k1"
        )
        capsys.readouterr()
        adapter_client = ScriptedClient(ReferenceProcurementPolicy())
        adapter = ProcurementAssistantAgent(lambda: adapter_client, model="scripted")
        traj = asyncio.run(adapter.run(_case(PROC_CONTEXT, request), CTX))
        direct_cart = tools.carts.open("t_acme", "k1")
        assert traj.final_state["cart/k1"]["lines"] == [
            {
                "sku": ln.sku,
                "qty": ln.qty,
                "supplier_id": ln.supplier_id,
                "unit_price": ln.unit_price,
            }
            for ln in direct_cart.lines
        ]
        # Same requests (model, system, tools, output config) and same conversation.
        assert adapter_client.requests == direct_client.requests

    @pytest.mark.parametrize(
        ("reply", "total"),
        [
            ("Cart total: $2,398.40.", 2398.4),
            ("The running total is $12.", 12.0),
            ("subtotal $5.00 ... Total: $7.50", 7.5),
            ("Nothing was added.", None),
        ],
    )
    def test_stated_total(self, reply: str, total: float | None) -> None:
        assert stated_total(reply) == total

    def test_request_grammar_rejects_free_text(self) -> None:
        with pytest.raises(ValueError, match="not a procurement request"):
            parse_request("buy me some metformin")


_product = st.sampled_from(
    ["Metformin HCl 500 mg", "Insulin glargine 100 U/mL", "Lisinopril 10 mg"]
)
_item = st.builds(
    RequestItem,
    qty=st.integers(1, 10_000),
    product=_product,
    criterion=st.just("lowest_price"),
) | st.builds(
    RequestItem,
    qty=st.integers(1, 10_000),
    product=_product,
    criterion=st.just("supplier"),
    supplier_name=st.sampled_from(["McKesson", "Cardinal Health", "AmerisourceBergen"]),
)


@given(st.lists(_item, min_size=1, max_size=4))
def test_request_grammar_round_trips(items: list[RequestItem]) -> None:
    assert parse_request(format_request(items)) == items


def test_runner_passes_trajectory_to_trajectory_aware_graders() -> None:
    from evalkit.runner import run_suite
    from evalkit.schemas import Grade, Verdict
    from evalkit.schemas.trajectory import Trajectory

    seen: list[int] = []

    class CountsCalls:
        id = "calls@1"

        def grade_trajectory(self, case: EvalCase, trajectory: Trajectory) -> Grade:
            seen.append(len(trajectory.tool_calls))
            return Grade(case_id=case.id, grader=self.id, verdict=Verdict.PASS, score=1.0)

    result = asyncio.run(
        run_suite(
            _compliance(),
            [_case(CART_CONTEXT)],
            CountsCalls(),
            run_id="r",
            project="p",
            suite="s",
            seed=0,
        )
    )
    assert seen == [7]
    assert result.run.summary is not None
    assert result.run.summary.n_passed == 1
    assert result.run.config["grader"] == "calls@1"


class TestLoaderCache:
    def test_repeat_imports_return_the_verified_module(self) -> None:
        first = import_agent_module("agents.procurement_assistant.stubs")
        assert import_agent_module("agents.procurement_assistant.stubs") is first
        assert _loader._VERIFIED["agents.procurement_assistant.stubs"] == (agents_root(), first)

    def test_cache_is_bypassed_when_sys_modules_changes(self) -> None:
        import sys

        dotted = "agents.procurement_assistant.stubs"
        first = import_agent_module(dotted)
        del sys.modules[dotted]
        try:
            second = import_agent_module(dotted)
            assert second is not first
            assert sys.modules[dotted] is second
        finally:
            sys.modules[dotted] = first
            _loader._VERIFIED.pop(dotted, None)
