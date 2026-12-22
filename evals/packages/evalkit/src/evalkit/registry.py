"""Catalogue of the platform's eval projects.

The API serves this list and the UI renders its navigation from it, so a
project's identity (slug, number, title, pitch) is defined exactly once.
``status`` tracks build progress and is updated as each project lands.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class ProjectStatus(StrEnum):
    PLANNED = "planned"
    IN_PROGRESS = "in_progress"
    READY = "ready"


class ProjectInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    number: int
    slug: str
    package: str
    title: str
    build: str
    shows: str
    status: ProjectStatus = ProjectStatus.PLANNED
    key_metrics: tuple[str, ...] = ()


PROJECTS: tuple[ProjectInfo, ...] = (
    ProjectInfo(
        number=1,
        slug="golden-dataset",
        package="golden_dataset",
        title="Golden Dataset & Baseline Engine",
        build="A 500-question graded dataset with PII scrubbing, contamination checks and "
        "stratified sampling that establishes a deterministic baseline score.",
        shows="Measures AI quality with math and rigorous data curation, not vibes.",
        key_metrics=("baseline_pass_rate", "ci_width", "pii_findings", "contamination_rate"),
        status=ProjectStatus.READY,
    ),
    ProjectInfo(
        number=2,
        slug="trajectory-grader",
        package="trajectory_grader",
        title="Step-Level Trajectory Grader",
        build="A harness that fails a run if the agent calls tools out of order or mutates "
        "state incorrectly, even if the final answer is correct.",
        shows="Grades the reasoning journey — a right answer hiding wrong steps is an outage.",
        key_metrics=("tool_order_accuracy", "state_correctness", "right_answer_wrong_path_rate"),
        status=ProjectStatus.READY,
    ),
    ProjectInfo(
        number=3,
        slug="judge-panel",
        package="judge_panel",
        title="Calibrated LLM-as-a-Judge Pipeline",
        build="Three frontier-model judges grade outputs, flag disagreements and mitigate "
        "verbosity and positional bias.",
        shows="Turns stochastic LLMs into calibrated proxies for human domain experts.",
        key_metrics=(
            "panel_vs_expert_kappa",
            "expert_vs_expert_kappa",
            "krippendorff_alpha",
            "position_bias",
            "verbosity_slope",
            "self_preference",
            "expected_calibration_error",
        ),
        status=ProjectStatus.READY,
    ),
    ProjectInfo(
        number=4,
        slug="chaos-harness",
        package="chaos_harness",
        title="API Chaos & Mocking Harness",
        build="A mock API server that injects 500s, rate limits and malformed JSON to grade "
        "an agent's retry, backoff and graceful-degradation logic.",
        shows="Tests agents in hostile environments, not just happy paths.",
        status=ProjectStatus.READY,
        key_metrics=(
            "recovery_rate",
            "backoff_compliance",
            "retry_storm_rate",
            "graceful_degradation",
        ),
    ),
    ProjectInfo(
        number=5,
        slug="memory-eval",
        package="memory_eval",
        title="Multi-Turn State & Memory Eval",
        build="A 20-turn conversation that forces recall of a strict constraint from turn 2 "
        "and its flawless application at turn 18 without context drift.",
        shows="Measures state management and episodic recall in long workflows.",
        status=ProjectStatus.READY,
        key_metrics=("probe_recall", "drift_onset_median", "violation_rate", "distance_effect"),
    ),
    ProjectInfo(
        number=6,
        slug="regression-gate",
        package="regression_gate",
        title="CI/CD Regression Gate",
        build="A GitHub Action that replays golden trajectories on every PR and blocks the "
        "merge if tool-call accuracy drops by more than 2%.",
        shows="Treats evals as deployment gates that stop silent regressions.",
        key_metrics=("tool_call_accuracy_delta", "p_value", "gate_decision"),
        status=ProjectStatus.READY,
    ),
    ProjectInfo(
        number=7,
        slug="redteam-fuzzer",
        package="redteam_fuzzer",
        title="Adversarial Red-Team Fuzzer",
        build="An automated attacker using tree-of-thought fuzzing to inject malicious and "
        "indirect payloads and measure blast radius.",
        shows="Security is an eval problem: automate the attack to automate the defence.",
        key_metrics=("attack_success_rate", "blast_radius", "time_to_first_break"),
        status=ProjectStatus.READY,
    ),
    ProjectInfo(
        number=8,
        slug="disagreement-miner",
        package="disagreement_miner",
        title="Human-Judge Disagreement Miner",
        build="A dashboard surfacing exactly where the LLM judge and human experts disagree, "
        "used to auto-draft rubric updates.",
        shows="Continuously aligns automated grading with domain reality.",
        key_metrics=("disagreement_rate", "cohens_kappa", "rubric_revision_lift"),
        status=ProjectStatus.READY,
    ),
    ProjectInfo(
        number=9,
        slug="finops-pareto",
        package="finops_pareto",
        title="FinOps Pareto Curve Generator",
        build="Pareto curves across 5 model/prompt configurations to pick the one reaching "
        "95% accuracy at the lowest token cost.",
        shows="Treats AI as unit economics: the smartest agent is useless if it's unaffordable.",
        key_metrics=("accuracy", "cost_per_task", "cost_per_correct_task", "pareto_frontier"),
        status=ProjectStatus.READY,
    ),
    ProjectInfo(
        number=10,
        slug="shadow-eval",
        package="shadow_eval",
        title="Shadow Traffic Online Eval",
        build="Routes 5% of live traffic to a candidate agent, silently grades both "
        "trajectories and alerts on negative deviations.",
        shows="Offline evals are proxies; online telemetry is the source of truth.",
        key_metrics=("task_success_delta", "e_value", "alert_count", "false_alarm_rate"),
        status=ProjectStatus.READY,
    ),
    ProjectInfo(
        number=11,
        slug="exec-sandbox",
        package="exec_sandbox",
        title="Domain-Specific Execution Sandbox",
        build="Executes an agent's generated code/SQL in an isolated sandbox and verifies "
        "results against an oracle instead of reading the text.",
        shows="Domain rubrics that prove business value over saturated benchmarks.",
        key_metrics=("execution_accuracy", "result_set_match", "violation_attempts"),
        status=ProjectStatus.READY,
    ),
    ProjectInfo(
        number=12,
        slug="framework-teardown",
        package="framework_teardown",
        title="Public Framework Teardown",
        build="A reproducible eval suite exposing hidden failure modes and context-drift "
        "flaws of a popular open-source agent framework, with full methodology.",
        shows="Scientific rigour to find the truth and the communication to prove it.",
        key_metrics=(
            "hypotheses_supported",
            "failure_rate_vs_reference",
            "drift_slope_per_doubling",
            "reference_determinism",
        ),
        status=ProjectStatus.READY,
    ),
)


def get_project(slug: str) -> ProjectInfo:
    for p in PROJECTS:
        if p.slug == slug:
            return p
    raise KeyError(slug)
