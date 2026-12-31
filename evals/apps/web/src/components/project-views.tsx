import type { ComponentType } from "react"

import { ChaosHarnessView } from "@/components/chaos-harness/chaos-harness-view"
import { DisagreementMinerView } from "@/components/disagreement-miner/disagreement-miner-view"
import { FinopsParetoView } from "@/components/finops-pareto/finops-pareto-view"
import { ExecSandboxView } from "@/components/exec-sandbox/exec-sandbox-view"
import { GoldenDatasetView } from "@/components/golden/golden-view"
import { FrameworkTeardownView } from "@/components/framework-teardown/framework-teardown-view"
import { JudgePanelView } from "@/components/judge-panel/judge-panel-view"
import { MemoryEvalView } from "@/components/memory-eval/memory-eval-view"
import { RedteamFuzzerView } from "@/components/redteam-fuzzer/redteam-fuzzer-view"
import { RegressionGateView } from "@/components/regression-gate/regression-gate-view"
import { ShadowEvalView } from "@/components/shadow-eval/shadow-eval-view"
import { TrajectoryGraderView } from "@/components/trajectory/trajectory-view"

/**
 * Project-specific dashboards, keyed by registry slug. Projects without an
 * entry fall back to the generic overview + runs layout.
 */
export const PROJECT_VIEWS: Partial<Record<string, ComponentType>> = {
  "golden-dataset": GoldenDatasetView,
  "trajectory-grader": TrajectoryGraderView,
  "judge-panel": JudgePanelView,
  "framework-teardown": FrameworkTeardownView,
  "regression-gate": RegressionGateView,
  "chaos-harness": ChaosHarnessView,
  "memory-eval": MemoryEvalView,
  "redteam-fuzzer": RedteamFuzzerView,
  "exec-sandbox": ExecSandboxView,
  "disagreement-miner": DisagreementMinerView,
  "finops-pareto": FinopsParetoView,
  "shadow-eval": ShadowEvalView,
}
