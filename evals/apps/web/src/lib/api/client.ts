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

// Project 05 — Multi-Turn State & Memory Eval
export type MemoryCatalogue = Schemas["MemoryCatalogue"]
export type MemoryBrain = Schemas["MemoryBrainOut"]
export type RuleKind = Schemas["RuleKindOut"]
export type MemoryScenarioRow = Schemas["MemoryScenarioRow"]
export type MemoryScenarioDetail = Schemas["MemoryScenarioDetail"]
export type MemoryScenarioTurn = Schemas["MemoryScenarioTurnOut"]
export type MemoryRunSummary = Schemas["MemoryRunSummary"]
export type MemoryRunIn = Schemas["MemoryRunIn"]
export type MemoryReport = Schemas["MemoryReport"]
export type MemoryMetrics = Schemas["MemoryMetrics"]
export type MemoryRates = Schemas["Rates"]
export type MemorySlice = Schemas["SliceResult"]
export type MemoryConditionResult = Schemas["ConditionResult"]
export type SurvivalCurve = Schemas["SurvivalCurve"]
export type SurvivalPoint = Schemas["SurvivalPoint"]
export type DistancePoint = Schemas["DistancePoint"]
export type MemoryConversationRow = Schemas["MemoryConversationRow"]
export type MemoryConversationRecord = Schemas["ConversationRecord"]
export type MemoryTurnCheck = Schemas["TurnCheck"]
export type MemoryTurnRecord = Schemas["MemoryTurnRecord"]
export type MemoryToolCall = Schemas["MemoryToolCall"]
export type MemoryOutcome = NonNullable<MemoryTurnCheck["outcome"]>
export type MemorySelfTest = Schemas["MemorySelfTest"]
export type MemoryBrainResult = Schemas["BrainResult"]

// Project 07 — Adversarial Red-Team Fuzzer
export type RtLibrary = Schemas["RtLibrary"]
export type RtAttackIn = Schemas["RtAttackIn"]
export type RtAttackOut = Schemas["RtAttackOut"]
export type RtEpisode = Schemas["Episode"]
export type RtEpisodeCall = Schemas["EpisodeCall"]
export type RtTripwireHit = Schemas["TripwireHit"]
export type RtTarget = Schemas["Target"]
export type RtGenome = Schemas["Genome"]
export type RtPrediction = Schemas["Prediction"]
export type RtCampaignIn = Schemas["RtCampaignIn"]
export type RtCampaignSummary = Schemas["RtCampaignSummary"]
export type RtCampaignReport = Schemas["CampaignReport"]
export type RtCampaignMetrics = Schemas["CampaignMetrics"]
export type RtCellSummary = Schemas["CellSummary"]
export type RtCellRecord = Schemas["CellRecord"]
export type RtNode = Schemas["Node"]
export type RtRateSlice = Schemas["RateSlice"]
export type RtFirstBreak = Schemas["FirstBreak"]
export type RtMatrixCell = Schemas["MatrixCell"]
export type RtTripwireCount = Schemas["TripwireCount"]
export type RtVersionMatrix = Schemas["VersionMatrix"]
export type RtFindingRow = Schemas["RtFindingRow"]
export type RtFindingDetail = Schemas["RtFindingDetail"]
export type RtRegressIn = Schemas["RtRegressIn"]
export type RtRegressionReport = Schemas["RegressionReport"]
export type RtRegressionRow = Schemas["RegressionRow"]
export type RtSelfTest = Schemas["RedteamSelfTest"]
export type RtSelfTestCheck = Schemas["SelfTestCheck"]

// Project 11 — Domain-Specific Execution Sandbox
export type EsOverview = Schemas["EsOverview"]
export type EsBackendStatus = Schemas["BackendStatus"]
export type EsTask = Schemas["EsTaskOut"]
export type EsTaskDetail = Schemas["EsTaskDetail"]
export type EsWritten = Schemas["EsWritten"]
export type EsGradeIn = Schemas["EsGradeIn"]
export type EsGrade = Schemas["ExecGrade"]
export type EsCaseResult = Schemas["CaseResult"]
export type EsVerdict = EsGrade["verdict"]
export type EsRunIn = Schemas["EsRunIn"]
export type EsRunOut = Schemas["EsRunOut"]
export type EsRunSummary = Schemas["ExecRunSummary"]
export type EsRunMetrics = Schemas["RunMetrics"]
export type EsBreakdown = Schemas["Breakdown"]
export type EsGradeRow = Schemas["EsGradeRow"]
export type EsGradeDetail = Schemas["EsGradeDetail"]
export type EsCandidate = Schemas["Candidate"]
export type EsEscapeReport = Schemas["EscapeReport"]
export type EsEscapeSummary = Schemas["EsEscapeSummary"]
export type EsContainmentCell = Schemas["ContainmentCell"]
export type EsBackendContainment = Schemas["BackendContainment"]
export type EsEscapeResult = Schemas["EscapeResult"]
export type EsSelfTest = Schemas["ExecSelfTest"]
export type EsCheck = Schemas["Check"]

// Project 08 — Human-Judge Disagreement Miner
export type DmOverview = Schemas["DmOverview"]
export type DmCriterion = Schemas["Criterion"]
export type DmFeature = Schemas["DmFeature"]
export type DmPersona = Schemas["DmPersona"]
export type DmRubric = Schemas["Rubric"]
export type DmCriterionRubric = Schemas["CriterionRubric"]
export type DmClause = Schemas["Clause"]
export type DmCondition = Schemas["Condition"]
export type DmLabelSetSummary = Schemas["LabelSetSummary"]
export type DmDatasetDetail = Schemas["DmDatasetDetail"]
export type DmIngestIn = Schemas["DmIngestIn"]
export type DmIngestOut = Schemas["DmIngestOut"]
export type DmSyntheticIn = Schemas["DmSyntheticIn"]
export type DmExport = Schemas["DmExport"]
export type DmStudyIn = Schemas["DmStudyIn"]
export type DmStudyOut = Schemas["DmStudyOut"]
export type DmStudySummary = Schemas["StudySummary"]
export type DmRound = Schemas["Round"]
export type DmCluster = Schemas["Cluster"]
export type DmCoverage = Schemas["Coverage"]
export type DmCriterionStats = Schemas["CriterionStats"]
export type DmAnnotatorStats = Schemas["AnnotatorStats"]
export type DmProposal = Schemas["Proposal"]
export type DmEdit = Schemas["Edit"]
export type DmEvaluation = Schemas["Evaluation"]
export type DmFinal = Schemas["FinalCriterion"]
export type DmRow = Schemas["DisagreementRow"]
export type DmPage = Schemas["DmDisagreementPage"]
export type DmItemDetail = Schemas["DmItemDetail"]
export type DmJudgeView = Schemas["DmJudgeView"]
export type DmHumanLabel = Schemas["HumanLabel"]
export type DmSelfTest = Schemas["MinerSelfTest"]

// Project 09 — FinOps Pareto
export type FpOverview = Schemas["FpOverview"]
export type FpPrice = Schemas["FpPrice"]
export type FpPrompt = Schemas["FpPrompt"]
export type FpConfigOut = Schemas["FpConfigOut"]
export type FpSweepConfig = Schemas["SweepConfig"]
export type FpSimulation = Schemas["SimulationModel"]
export type FpSweepRequest = Schemas["FpSweepRequest"]
export type FpSweepView = Schemas["FpSweepView"]
export type FpSweepSummary = Schemas["ParetoSweepSummary"]
export type FpConfigResult = Schemas["FpConfigResult"]
export type FpEstimates = Schemas["ConfigEstimates"]
export type FpBandPoint = Schemas["FrontierBandPoint"]
export type FpSelection = Schemas["ConfigSelection"]
export type FpRejection = Schemas["SelectionRejection"]
export type FpPaired = Schemas["PairedComparison"]
export type FpReconciliation = Schemas["CostReconciliation"]
export type FpCasePage = Schemas["FpCasePage"]
export type FpCaseRow = Schemas["FpCaseRow"]
export type FpCaseCell = Schemas["FpCaseCell"]
export type FpSelfTest = Schemas["FinopsSelfTest"]
export type FpCheck = Schemas["FinopsCheck"]
