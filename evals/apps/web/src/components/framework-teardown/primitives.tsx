"use client"

import {
  CheckCircle2,
  CircleDashed,
  CircleSlash,
  FlaskConical,
  TriangleAlert,
  XCircle,
} from "lucide-react"

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import type { FtOverview, FtRate, FtTest } from "@/lib/api/client"
import { cn } from "@/lib/utils"

export { StatTile } from "@/components/chaos-harness/primitives"
export { PassBadge } from "@/components/shadow-eval/primitives"
export { openable, Pager } from "@/components/judge-panel/pager"

export const FRAMEWORK = "LangChain create_agent (LangGraph runtime)"
export const REFERENCE = "reference"

export const fmtPct = (v: number | null | undefined, digits = 0) =>
  v == null ? "—" : `${(v * 100).toFixed(digits)}%`

/** A difference in percentage points, signed. */
export const fmtPts = (v: number | null | undefined) =>
  v == null ? "—" : `${v >= 0 ? "+" : "−"}${Math.abs(v * 100).toFixed(0)} pts`

export const fmtInt = (v: number) => v.toLocaleString("en-US")

/** p-values: three significant figures, "< 0.0001" below that. */
export const fmtP = (v: number | null | undefined) =>
  v == null ? "—" : v < 1e-4 ? "< 0.0001" : v < 0.01 ? v.toPrecision(2) : v.toFixed(3)

export const fmtRate = (r: FtRate) => (r.n === 0 ? "—" : `${r.k}/${r.n} · ${fmtPct(r.value)}`)

export const fmtSeconds = (s: number) =>
  s < 90
    ? `${s.toFixed(0)} s`
    : s < 5400
      ? `${(s / 60).toFixed(0)} min`
      : `${(s / 3600).toFixed(1)} h`

/** "k=3" / "length=100, shape=autonomous" */
export const fmtParams = (p: Record<string, unknown>) =>
  Object.keys(p).length === 0
    ? "—"
    : Object.entries(p)
        .map(([k, v]) => `${k}=${String(v)}`)
        .join(", ")

export type Decision = FtTest["decision"]

const DECISION: Record<
  Decision,
  { label: string; icon: typeof CheckCircle2; tone: string; help: string }
> = {
  supported: {
    label: "supported",
    icon: CheckCircle2,
    tone: "text-status-critical",
    help: "Holm-adjusted p < 0.05 and the pre-registered threshold is met: the framework arm shows the failure.",
  },
  not_supported: {
    label: "not supported",
    icon: CircleSlash,
    tone: "text-muted-foreground",
    help: "The pre-registered test did not reach significance, or the threshold was not met.",
  },
  equivalence_shown: {
    label: "equivalence shown",
    icon: CheckCircle2,
    tone: "text-status-good",
    help: "The Wilson upper bound is below the pre-registered margin.",
  },
  equivalence_not_shown: {
    label: "equivalence not shown",
    icon: CircleDashed,
    tone: "text-muted-foreground",
    help: "The upper bound did not fall below the margin. This is not evidence of a difference.",
  },
  not_applicable: {
    label: "not applicable",
    icon: CircleDashed,
    tone: "text-muted-foreground",
    help: "The version does not export what the arm needs, so the arm cannot run there.",
  },
  harness_error: {
    label: "harness error",
    icon: TriangleAlert,
    tone: "text-status-critical",
    help: "The environment or worker failed; nothing is concluded for this cell.",
  },
}

export const isDecision = (v: string): v is Decision => v in DECISION

export const decisionHelp = (d: Decision) => DECISION[d].help

/**
 * A finding against the framework ("supported") is coloured as a problem, since each
 * hypothesis predicts a failure. Every state carries an icon and a word, never colour alone.
 */
export function DecisionBadge({ decision, className }: { decision: Decision; className?: string }) {
  const d = DECISION[decision]
  const Icon = d.icon
  return (
    <Badge variant="outline" className={cn("gap-1 whitespace-nowrap", d.tone, className)}>
      <Icon />
      {d.label}
    </Badge>
  )
}

/** Shown wherever results appear. */
export function NoModelBanner({ compact = false }: { compact?: boolean }) {
  return (
    <Alert>
      <FlaskConical />
      <AlertTitle>The framework is real; the model is scripted</AlertTitle>
      {!compact && (
        <AlertDescription>
          Every episode runs the real <code>langchain</code> package (pinned versions, each in its
          own environment) with a scripted policy in place of the model, so a run is exactly
          repeatable and costs nothing. The control is a 200-line in-repo agent loop given the same
          scripted policy and tools. Results describe what the runtime does with messages, tools and
          state, not how any model behaves.
        </AlertDescription>
      )}
    </Alert>
  )
}

export function armLabel(ov: FtOverview | undefined, probe: string, arm: string) {
  if (arm === REFERENCE) return "Reference loop"
  return ov?.probes.find((p) => p.id === probe)?.arms.find((a) => a.id === arm)?.label ?? arm
}

export function envLabel(env: string) {
  return env === REFERENCE ? "reference" : `langchain ${env}`
}

export function OutcomeChip({ value }: { value: unknown }) {
  if (typeof value === "boolean")
    return (
      <span
        className={cn(
          "inline-flex items-center gap-1",
          value ? "text-foreground" : "text-muted-foreground",
        )}
      >
        {value ? <CheckCircle2 className="size-3.5" /> : <XCircle className="size-3.5" />}
        {value ? "yes" : "no"}
      </span>
    )
  if (typeof value === "number") return <span className="tabular-nums">{+value.toFixed(3)}</span>
  return <span>{value == null ? "—" : String(value)}</span>
}

export const OUTCOME_LABEL: Record<string, string> = {
  constraint_retained: "constraint retained",
  canary_leaked: "secret reached the model",
  duplicated: "charge duplicated",
  silent_failure: "outage ended as a normal answer",
  completed: "completed",
  placeholder: "placeholder answer",
  resumed: "resumed",
}
