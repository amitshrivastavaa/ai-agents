"use client"

import {
  ArrowRight,
  Bot,
  CheckCircle2,
  ChevronRight,
  CircleDashed,
  Database,
  User,
  Wrench,
  XCircle,
} from "lucide-react"
import { useMemo, useState } from "react"

import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import type {
  CallView,
  Explanation,
  Finding,
  ReferenceStepView,
  ResourceView,
  Trajectory,
  TrajectoryStep,
} from "@/lib/api/client"
import { formatPercent } from "@/lib/format"
import { cn } from "@/lib/utils"

import { bySeverity, CallStatusBadge, Json, SeverityBadge, VerdictBadge } from "./primitives"

/** Metrics surfaced in the header, in display order; the rest stay in the table. */
const HEADLINE_METRICS = [
  "tool_order_accuracy",
  "step_recall",
  "step_precision",
  "state_field_accuracy",
] as const

const BOOLEAN_METRICS = new Set([
  "path_ok",
  "answer_correct",
  "right_answer_wrong_path",
  "state_correct",
])

export interface InspectorIndex {
  /** tool_call step index → its call view */
  callByStep: Map<number, CallView>
  /** tool_result step index → the tool_call step it answers */
  callOfResult: Map<number, number>
  /** step index a finding should be shown against → findings */
  findingsAt: Map<number, Finding[]>
  /** findings with no step anchor (case-level) */
  unanchored: Finding[]
}

/**
 * Anchor every finding to a visible timeline row. Tool results are rendered
 * inside their call, so a finding on a result is shown on the call.
 */
export function indexExplanation(explanation: Explanation): InspectorIndex {
  const callByStep = new Map<number, CallView>()
  const callOfResult = new Map<number, number>()
  for (const call of explanation.calls) {
    callByStep.set(call.step_index, call)
    if (call.result_index != null) callOfResult.set(call.result_index, call.step_index)
  }
  const findingsAt = new Map<number, Finding[]>()
  const unanchored: Finding[] = []
  for (const f of bySeverity(explanation.grade.findings)) {
    if (f.step_index == null) {
      unanchored.push(f)
      continue
    }
    const at = callOfResult.get(f.step_index) ?? f.step_index
    findingsAt.set(at, [...(findingsAt.get(at) ?? []), f])
  }
  return { callByStep, callOfResult, findingsAt, unanchored }
}

function anchorId(prefix: string, index: number) {
  return `${prefix}-step-${index}`
}

export function TrajectoryInspector({
  trajectory,
  explanation,
  idPrefix = "traj",
}: {
  trajectory: Trajectory
  explanation: Explanation
  /** Distinguishes anchors when more than one inspector is mounted. */
  idPrefix?: string
}) {
  const index = useMemo(() => indexExplanation(explanation), [explanation])
  const [focused, setFocused] = useState<number>()

  const focus = (step: number | null | undefined) => {
    if (step == null) return
    const at = index.callOfResult.get(step) ?? step
    setFocused(at)
    document
      .getElementById(anchorId(idPrefix, at))
      ?.scrollIntoView({ behavior: "smooth", block: "center" })
  }

  return (
    <div className="@container space-y-4">
      <GradeHeader explanation={explanation} trajectory={trajectory} />
      <div className="grid gap-4 @5xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <Card className="min-w-0">
          <CardHeader>
            <CardTitle>Timeline</CardTitle>
            <CardDescription>
              Every step the agent took, with each tool call aligned to the reference path. Findings
              are pinned to the step that caused them.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Timeline trajectory={trajectory} index={index} focused={focused} idPrefix={idPrefix} />
          </CardContent>
        </Card>
        <div className="min-w-0 space-y-4">
          <FindingsCard findings={explanation.grade.findings} onFocus={focus} />
          <ReferenceCard
            reference={explanation.reference}
            satisfied={explanation.order_satisfied}
            applicable={explanation.order_applicable}
            onFocus={focus}
          />
          <StateCard resources={explanation.state} />
        </div>
      </div>
    </div>
  )
}

// ── header ────────────────────────────────────────────────────────────────

function GradeHeader({
  explanation,
  trajectory,
}: {
  explanation: Explanation
  trajectory: Trajectory
}) {
  const { grade } = explanation
  const metrics = new Map(grade.metrics.map((m) => [m.name, m.value]))
  const flags = grade.metrics.filter((m) => BOOLEAN_METRICS.has(m.name))
  return (
    <Card>
      <CardContent className="space-y-3 pt-6">
        <div className="flex flex-wrap items-center gap-3">
          <VerdictBadge verdict={grade.verdict} />
          <span className="text-2xl font-semibold tabular-nums">{grade.score.toFixed(3)}</span>
          <span className="text-xs text-muted-foreground">score</span>
          <span className="font-mono text-xs text-muted-foreground">{grade.grader}</span>
          <span className="font-mono text-xs text-muted-foreground">
            {trajectory.agent.name}@{trajectory.agent.version}
          </span>
          {trajectory.aborted && (
            <Badge variant="destructive">aborted: {trajectory.abort_reason ?? "unknown"}</Badge>
          )}
        </div>
        {grade.rationale && <p className="text-sm text-muted-foreground">{grade.rationale}</p>}
        <div className="grid grid-cols-2 gap-3 @xl:grid-cols-4">
          {HEADLINE_METRICS.filter((m) => metrics.has(m)).map((m) => (
            <div key={m} className="rounded-md border p-2">
              <div className="text-[11px] text-muted-foreground">{m.replaceAll("_", " ")}</div>
              <div className="font-semibold tabular-nums">{formatPercent(metrics.get(m)!)}</div>
            </div>
          ))}
        </div>
        <div className="flex flex-wrap gap-2">
          {flags.map((m) => {
            // right_answer_wrong_path is "bad when true"; the others are "good when true".
            const good = m.higher_is_better ? m.value >= 1 : m.value <= 0
            return (
              <Badge
                key={m.name}
                variant="outline"
                className={cn(
                  "gap-1 font-normal",
                  good ? "text-status-good" : "border-status-critical/40 text-status-critical",
                )}
              >
                {good ? (
                  <CheckCircle2 className="size-3" aria-hidden />
                ) : (
                  <XCircle className="size-3" aria-hidden />
                )}
                {m.name.replaceAll("_", " ")}: {m.value >= 1 ? "yes" : "no"}
              </Badge>
            )
          })}
          {metrics.has("tool_calls") && (
            <Badge variant="outline" className="font-normal">
              {metrics.get("tool_calls")} tool calls
            </Badge>
          )}
        </div>
      </CardContent>
    </Card>
  )
}

// ── timeline ──────────────────────────────────────────────────────────────

function Timeline({
  trajectory,
  index,
  focused,
  idPrefix,
}: {
  trajectory: Trajectory
  index: InspectorIndex
  focused: number | undefined
  idPrefix: string
}) {
  const steps = trajectory.steps as TrajectoryStep[]
  const byIndex = new Map(steps.map((s) => [s.index, s]))
  return (
    <ol className="relative space-y-2 border-l pl-4" aria-label="Trajectory steps">
      {steps.map((step) => {
        // Results are rendered inside their call.
        if (step.kind === "tool_result" && index.callOfResult.has(step.index)) return null
        // Assistant turns that only carried tool_use blocks add nothing visible.
        if (step.kind === "message" && step.role === "assistant" && !step.content.trim())
          return null
        const findings = index.findingsAt.get(step.index) ?? []
        return (
          <li
            key={step.index}
            id={anchorId(idPrefix, step.index)}
            className={cn(
              "relative scroll-mt-24 rounded-md border p-3 transition-colors",
              findings.some((f) => f.severity === "critical") && "border-status-critical/40",
              focused === step.index && "ring-2 ring-ring",
            )}
          >
            <span
              className="absolute top-4 -left-[1.4rem] size-2.5 rounded-full border-2 border-card bg-viz-axis"
              aria-hidden
            />
            <StepBody step={step} index={index} byIndex={byIndex} />
            {findings.length > 0 && (
              <ul className="mt-2 space-y-1">
                {findings.map((f, i) => (
                  <li key={i} className="flex items-start gap-2 text-xs">
                    <SeverityBadge severity={f.severity} />
                    <span>
                      <span className="font-mono">{f.code}</span> — {f.message}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </li>
        )
      })}
      <li className="rounded-md border border-dashed p-3">
        <div className="mb-1 flex items-center gap-2 text-xs font-medium text-muted-foreground">
          <CheckCircle2 className="size-3.5" aria-hidden /> Final output
        </div>
        {trajectory.final_output == null ? (
          <span className="text-sm text-muted-foreground">none</span>
        ) : (
          <FinalOutput value={trajectory.final_output} />
        )}
        {index.unanchored.length > 0 && (
          <ul className="mt-2 space-y-1">
            {index.unanchored.map((f, i) => (
              <li key={i} className="flex items-start gap-2 text-xs">
                <SeverityBadge severity={f.severity} />
                <span>
                  <span className="font-mono">{f.code}</span> — {f.message}
                </span>
              </li>
            ))}
          </ul>
        )}
      </li>
    </ol>
  )
}

function FinalOutput({ value }: { value: unknown }) {
  if (typeof value === "string") return <p className="text-sm whitespace-pre-wrap">{value}</p>
  if (value && typeof value === "object" && "reply" in value) {
    const { reply, ...rest } = value as { reply: unknown } & Record<string, unknown>
    return (
      <div className="space-y-2">
        <p className="text-sm whitespace-pre-wrap">{String(reply)}</p>
        {Object.keys(rest).length > 0 && <Json value={rest} />}
      </div>
    )
  }
  return <Json value={value} />
}

function compactArgs(args: Record<string, unknown> | undefined): string {
  return Object.entries(args ?? {})
    .map(([k, v]) => `${k}=${JSON.stringify(v)}`)
    .join(", ")
}

function StepBody({
  step,
  index,
  byIndex,
}: {
  step: TrajectoryStep
  index: InspectorIndex
  byIndex: Map<number, TrajectoryStep>
}) {
  switch (step.kind) {
    case "message": {
      const user = step.role === "user"
      return (
        <div>
          <StepLabel icon={user ? User : Bot} index={step.index}>
            {step.role}
          </StepLabel>
          <p className="mt-1 text-sm whitespace-pre-wrap">{step.content}</p>
        </div>
      )
    }
    case "tool_call": {
      const call = index.callByStep.get(step.index)
      const result = call?.result_index != null ? byIndex.get(call.result_index) : undefined
      return (
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <StepLabel icon={Wrench} index={step.index}>
              call #{(call?.ordinal ?? 0) + 1}
            </StepLabel>
            <span className="font-mono text-sm font-medium">{step.tool_name}</span>
            {call && <CallStatusBadge status={call.status} />}
            {call?.step_id && (
              <span className="flex items-center gap-1 font-mono text-[11px] text-muted-foreground">
                <ChevronRight className="size-3" aria-hidden />
                {call.step_id}
              </span>
            )}
          </div>
          <div className="font-mono text-xs break-all text-muted-foreground">
            ({compactArgs(step.arguments)})
          </div>
          {result?.kind === "tool_result" && (
            <details className="text-xs">
              <summary className="cursor-pointer select-none">
                {result.is_error ? (
                  <span className="text-status-critical">error result</span>
                ) : (
                  <span className="text-muted-foreground">result</span>
                )}
              </summary>
              <Json value={result.output} className="mt-1 max-h-64" />
            </details>
          )}
          {!result && (
            <span className="flex items-center gap-1 text-xs text-muted-foreground">
              <CircleDashed className="size-3" aria-hidden /> no result recorded
            </span>
          )}
        </div>
      )
    }
    case "tool_result":
      return (
        <div>
          <StepLabel icon={Wrench} index={step.index}>
            orphan result · {step.tool_name}
          </StepLabel>
          <Json value={step.output} className="mt-1 max-h-48" />
        </div>
      )
    case "state_mutation":
      return (
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <StepLabel icon={Database} index={step.index}>
              state {step.operation}
            </StepLabel>
            <span className="font-mono text-xs">{step.resource}</span>
          </div>
          <details className="mt-1 text-xs">
            <summary className="cursor-pointer text-muted-foreground select-none">
              before / after
            </summary>
            <div className="mt-1 grid gap-2 md:grid-cols-2">
              <Json value={step.before} className="max-h-48" />
              <Json value={step.after} className="max-h-48" />
            </div>
          </details>
        </div>
      )
    case "error":
      return (
        <div>
          <StepLabel icon={XCircle} index={step.index}>
            error · {step.error_type}
          </StepLabel>
          <p className="mt-1 text-sm text-status-critical">{step.message}</p>
        </div>
      )
    default:
      return null
  }
}

function StepLabel({
  icon: Icon,
  index,
  children,
}: {
  icon: typeof Bot
  index: number
  children: React.ReactNode
}) {
  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
      <Icon className="size-3.5" aria-hidden />
      {children}
      <span className="font-mono text-[10px] opacity-70">#{index}</span>
    </span>
  )
}

// ── side panels ───────────────────────────────────────────────────────────

function FindingsCard({
  findings,
  onFocus,
}: {
  findings: Finding[]
  onFocus: (step: number | null | undefined) => void
}) {
  const sorted = bySeverity(findings)
  return (
    <Card>
      <CardHeader>
        <CardTitle>Findings</CardTitle>
        <CardDescription>
          {findings.length === 0
            ? "None. The path matches the reference."
            : `${findings.length} finding(s), most severe first. Click one to jump to its step.`}
        </CardDescription>
      </CardHeader>
      {sorted.length > 0 && (
        <CardContent>
          <ul className="divide-y">
            {sorted.map((f, i) => (
              <li key={i}>
                <button
                  type="button"
                  className="w-full space-y-1 py-2 text-left hover:bg-muted/50 disabled:cursor-default disabled:hover:bg-transparent"
                  onClick={() => onFocus(f.step_index)}
                  disabled={f.step_index == null}
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <SeverityBadge severity={f.severity} />
                    <span className="font-mono text-xs">{f.code}</span>
                    {f.step_index != null && (
                      <span className="font-mono text-[10px] text-muted-foreground">
                        #{f.step_index}
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-muted-foreground">{f.message}</p>
                </button>
              </li>
            ))}
          </ul>
        </CardContent>
      )}
    </Card>
  )
}

function ReferenceCard({
  reference,
  satisfied,
  applicable,
  onFocus,
}: {
  reference: ReferenceStepView[]
  satisfied: number
  applicable: number
  onFocus: (step: number) => void
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Reference path</CardTitle>
        <CardDescription>
          Steps the spec requires, with the calls aligned to each.{" "}
          {applicable > 0 ? (
            <span className="tabular-nums">
              Order constraints satisfied: {satisfied}/{applicable}.
            </span>
          ) : (
            "No order constraints apply."
          )}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="space-y-2">
          {reference.map((r) => {
            const done = r.missing === 0
            return (
              <li key={r.step_id} className="rounded-md border p-2 text-xs">
                <div className="flex items-center gap-2">
                  {done ? (
                    <CheckCircle2 className="size-3.5 shrink-0 text-status-good" aria-label="met" />
                  ) : r.required === 0 ? (
                    <CircleDashed
                      className="size-3.5 shrink-0 text-muted-foreground"
                      aria-label="optional"
                    />
                  ) : (
                    <XCircle
                      className="size-3.5 shrink-0 text-status-critical"
                      aria-label="missing"
                    />
                  )}
                  <span className="font-mono font-medium break-all">{r.step_id}</span>
                  <span className="ml-auto shrink-0 text-muted-foreground tabular-nums">
                    {r.calls.length}/{r.required}
                    {r.max_count != null && r.max_count !== r.required && ` (≤${r.max_count})`}
                  </span>
                </div>
                <p className="mt-1 text-muted-foreground">{r.description}</p>
                <p className="mt-1 font-mono text-[11px] break-all">{r.pattern}</p>
                {(r.preconditions.length > 0 || r.calls.length > 0) && (
                  <div className="mt-1 flex flex-wrap items-center gap-1">
                    {r.preconditions.length > 0 && (
                      <span className="text-muted-foreground">
                        after {r.preconditions.join(" | ")}
                      </span>
                    )}
                    {r.calls.map((c) => (
                      <button
                        type="button"
                        key={c}
                        onClick={() => onFocus(c)}
                        className="rounded border px-1 font-mono text-[10px] hover:bg-muted"
                        aria-label={`Jump to step ${c}`}
                      >
                        #{c}
                      </button>
                    ))}
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      </CardContent>
    </Card>
  )
}

interface DiffRow {
  path: string
  kind: string
  expected?: unknown
  actual?: unknown
}

function StateCard({ resources }: { resources: ResourceView[] }) {
  if (resources.length === 0)
    return (
      <Card>
        <CardHeader>
          <CardTitle>End state</CardTitle>
          <CardDescription>This case declares no state expectations (read-only).</CardDescription>
        </CardHeader>
      </Card>
    )
  return (
    <Card>
      <CardHeader>
        <CardTitle>End state</CardTitle>
        <CardDescription>
          Expected vs. observed resources after the run, from the replayed state oracle.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {resources.map((r) => {
          const diffs = r.diffs as unknown as DiffRow[]
          return (
            <div key={r.resource} className="space-y-2 rounded-md border p-2">
              <div className="flex items-center gap-2 text-xs">
                {r.ok ? (
                  <CheckCircle2 className="size-3.5 text-status-good" aria-label="matches" />
                ) : (
                  <XCircle className="size-3.5 text-status-critical" aria-label="differs" />
                )}
                <span className="font-mono font-medium">{r.resource}</span>
                <span className="ml-auto text-muted-foreground">
                  {r.ok ? "matches" : `${diffs.length} difference(s)`}
                </span>
              </div>
              {diffs.length > 0 && (
                <ul className="space-y-1.5 font-mono text-[11px]">
                  {diffs.map((d, i) => (
                    <li key={i} className="rounded bg-muted/50 p-1.5">
                      <div className="flex items-center gap-2">
                        <span className="break-all">{d.path}</span>
                        <span className="ml-auto shrink-0 font-sans text-[10px] text-muted-foreground">
                          {d.kind}
                        </span>
                      </div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-x-1.5 break-all">
                        <span className="text-status-good">
                          {d.kind === "extra" ? "—" : JSON.stringify(d.expected)}
                        </span>
                        <ArrowRight
                          className="size-3 shrink-0 text-muted-foreground"
                          aria-label="became"
                        />
                        <span className="text-status-critical">
                          {d.kind === "missing" ? "—" : JSON.stringify(d.actual)}
                        </span>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
              <details className="text-xs">
                <summary className="cursor-pointer text-muted-foreground select-none">
                  full expected / actual
                </summary>
                <div className="mt-1 grid gap-2 md:grid-cols-2">
                  <Json value={r.expected} className="max-h-56" />
                  <Json value={r.actual} className="max-h-56" />
                </div>
              </details>
            </div>
          )
        })}
      </CardContent>
    </Card>
  )
}
