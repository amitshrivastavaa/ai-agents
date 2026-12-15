import createClient from "openapi-fetch"

import type { components, paths } from "./generated/schema"

/**
 * Typed API client. Requests go to same-origin `/api/v1/*`, which
 * next.config.ts rewrites to the FastAPI service (EVALS_API_URL), so the
 * browser never needs CORS or knowledge of the backend host.
 */
export const api = createClient<paths>({ baseUrl: "" })

export type Schemas = components["schemas"]
export type ProjectInfo = Schemas["ProjectInfo"]
export type EvalRun = Schemas["EvalRun"]
export type Health = Schemas["Health"]
export type CaseResult = Schemas["CaseResultOut"]
export type Estimate = Schemas["Estimate"]

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status?: number,
  ) {
    super(message)
    this.name = "ApiError"
  }
}

/** Unwrap an openapi-fetch result, throwing a typed error on failure. */
export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.data === undefined) {
    const detail =
      typeof result.error === "object" && result.error && "detail" in result.error
        ? String((result.error as { detail: unknown }).detail)
        : result.response.statusText
    throw new ApiError(detail || "request failed", result.response.status)
  }
  return result.data
}

// Project 01 — Golden Dataset
export type DatasetSummary = Schemas["DatasetSummary"]
export type DatasetManifest = Schemas["DatasetManifest"]
export type AuditReport = Schemas["AuditReport"]
export type CasePage = Schemas["CasePage"]
export type CaseOut = Schemas["CaseOut"]
export type BaselineSummary = Schemas["BaselineSummary"]
export type Baseline = Schemas["Baseline"]
export type BaselineDiff = Schemas["BaselineDiff"]

// Project 02 — Trajectory Grader
export type SuiteOut = Schemas["SuiteOut"]
export type SuiteManifest = Schemas["SuiteManifest"]
export type TrajectoryCasePage = Schemas["TrajectoryCasePage"]
export type TrajectoryCase = Schemas["CaseSummary"]
export type TrajectoryCaseDetail = Schemas["CaseDetail"]
export type TrajectorySpec = Schemas["TrajectorySpec"]
export type PolicyOut = Schemas["PolicyOut"]
export type SimulationOut = Schemas["SimulationOut"]
export type Explanation = Schemas["Explanation"]
export type CallView = Schemas["CallView"]
export type CallStatus = Schemas["CallStatus"]
export type ReferenceStepView = Schemas["ReferenceStepView"]
export type ResourceView = Schemas["ResourceView"]
export type Grade = Schemas["Grade"]
export type Finding = Schemas["Finding"]
export type Severity = Schemas["Severity"]
export type Verdict = Schemas["Verdict"]
export type Trajectory = Schemas["Trajectory"]
export type TrajectoryStep = Trajectory["steps"][number]
export type SelfTestReport = Schemas["SelfTestReport"]
export type PolicyResult = Schemas["PolicyResult"]
export type TrajectoryRunReport = Schemas["TrajectoryRunReport"]
export type RunCaseRow = Schemas["RunCaseRow"]
export type RunCaseDetail = Schemas["RunCaseDetail"]

// Project 06 — Regression Gate
export type GateReport = Schemas["GateReport"]
export type GateComparison = Schemas["Comparison"]
export type MetricComparison = Schemas["MetricComparison"]
export type GateReason = Schemas["GateReason"]
export type GateDecision = Schemas["Decision"]
export type CaseChange = Schemas["CaseChange"]
export type DriftSummary = Schemas["DriftSummary"]
export type GateStratumDelta = Schemas["GateStratumDelta"]
export type GatePolicy = Schemas["GatePolicy"]
export type GatePolicyOut = Schemas["GatePolicyOut"]
export type GoldenOut = Schemas["GoldenOut"]
export type GoldenManifest = Schemas["GoldenManifest"]
export type CheckSummary = Schemas["CheckSummary"]
export type CheckCaseRow = Schemas["CheckCaseRow"]
export type CheckCaseDetail = Schemas["CheckCaseDetail"]
export type CaseSideOut = Schemas["CaseSideOut"]
export type ReplayOutcome = Schemas["ReplayOutcome"]
export type Divergence = Schemas["Divergence"]
export type MutationOut = Schemas["MutationOut"]
export type GateSelfTest = Schemas["GateSelfTest"]
export type MutationResult = Schemas["MutationResult"]

// Project 04 — API Chaos & Mocking Harness
export type ChaosCatalogue = Schemas["ChaosCatalogue"]
export type ChaosClient = Schemas["ClientOut"]
export type ChaosBrain = Schemas["BrainOut"]
export type ChaosProbe = Schemas["ProbeOut"]
export type ChaosFaultKind = Schemas["FaultKindOut"]
export type FaultPlan = Schemas["FaultPlan"]
export type ChaosReport = Schemas["ChaosReport"]
export type ChaosMetrics = Schemas["ChaosMetrics"]
export type ChaosRunSummary = Schemas["ChaosRunSummary"]
export type ChaosRunIn = Schemas["ChaosRunIn"]
export type ChaosCaseRow = Schemas["ChaosCaseRow"]
export type ChaosCaseDetail = Schemas["ChaosCaseDetail"]
export type ChaosCaseRun = Schemas["ChaosCaseRun"]
export type ChaosCaseOutcome = Schemas["ChaosCaseOutcome"]
export type ChaosOutcomeClass = ChaosCaseOutcome["outcome"]
export type RequestRecord = Schemas["RequestRecord"]
export type ToolOutcome = Schemas["ToolOutcome"]
export type ProbeFinding = Schemas["ProbeFinding"]
export type ChaosSelfTest = Schemas["ChaosSelfTest"]
export type ChaosCell = Schemas["CellResult"]
