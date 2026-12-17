"use client"

import { CheckCircle2, XCircle } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import type { DmClause, DmCondition, DmFeature, DmProposal } from "@/lib/api/client"
import { cn } from "@/lib/utils"

export const SCALE: Record<number, string> = { 0: "fail", 1: "partial", 2: "meets" }

/** κ with a sign, three decimals; "–" for a missing value. */
export const fmtK = (v: number | null | undefined) => (v == null ? "–" : v.toFixed(3))
export const fmtSigned = (v: number) => `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(3)}`

export function ScoreChip({
  score,
  muted = false,
}: {
  score: number | null | undefined
  muted?: boolean
}) {
  if (score == null) return <span className="text-xs text-muted-foreground">split</span>
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-xs tabular-nums",
        muted && "text-muted-foreground",
      )}
      title={SCALE[score]}
    >
      {score}
      <span className="text-[10px] text-muted-foreground">{SCALE[score]}</span>
    </span>
  )
}

const KINDS: Record<string, { label: string; tone: string }> = {
  agree: { label: "agrees", tone: "border-status-good/40 text-status-good" },
  judge_lenient: {
    label: "judge too lenient",
    tone: "border-status-critical/40 text-status-critical",
  },
  judge_strict: {
    label: "judge too strict",
    tone: "border-status-critical/40 text-status-critical",
  },
  humans_split: { label: "experts split", tone: "text-muted-foreground" },
}

export function KindBadge({ kind }: { kind: string }) {
  const k = KINDS[kind] ?? { label: kind, tone: "" }
  return (
    <Badge variant="outline" className={cn("whitespace-nowrap", k.tone)}>
      {k.label}
    </Badge>
  )
}

const DECISIONS: Record<DmProposal["decision"], { label: string; tone: string }> = {
  accepted: { label: "accepted", tone: "border-status-good/40 text-status-good" },
  rejected: { label: "rejected", tone: "border-status-critical/40 text-status-critical" },
  superseded: { label: "superseded", tone: "text-muted-foreground" },
  no_rule: { label: "no rule found", tone: "text-muted-foreground" },
  error: { label: "error", tone: "border-status-critical/40 text-status-critical" },
}

export function DecisionBadge({ decision }: { decision: DmProposal["decision"] }) {
  const d = DECISIONS[decision]
  return (
    <Badge variant="outline" className={cn("whitespace-nowrap", d.tone)}>
      {d.label}
    </Badge>
  )
}

const STATUS: Record<string, { label: string; tone: string; help: string }> = {
  actionable: {
    label: "actionable",
    tone: "border-viz-1/50 text-foreground",
    help: "Large enough and the experts agree with each other: a rubric edit can address it.",
  },
  contested: {
    label: "contested: route to people",
    tone: "border-status-critical/40 text-status-critical",
    help: "The experts disagree with each other here. No rubric edit is drafted; settle the policy first.",
  },
  small: {
    label: "small",
    tone: "text-muted-foreground",
    help: "Too few cells to tell a pattern from noise.",
  },
}

export function ClusterStatus({ status }: { status: string }) {
  const s = STATUS[status] ?? { label: status, tone: "", help: "" }
  return (
    <Badge variant="outline" className={cn("whitespace-nowrap", s.tone)} title={s.help}>
      {s.label}
    </Badge>
  )
}

export function PassBadge({ passed }: { passed: boolean }) {
  const Icon = passed ? CheckCircle2 : XCircle
  return (
    <Badge
      variant="outline"
      className={cn(
        "gap-1",
        passed
          ? "border-status-good/40 text-status-good"
          : "border-status-critical/40 text-status-critical",
      )}
    >
      <Icon aria-hidden />
      {passed ? "PASS" : "FAIL"}
    </Badge>
  )
}

/** A condition in words, using the feature vocabulary when it is known. */
export function conditionText(c: DmCondition, features: Record<string, DmFeature>): string {
  const f = features[c.feature]
  const op = c.op ?? "is"
  const value = c.value ?? true
  if (f?.kind === "bool" && op === "is") return value ? f.yes : f.no
  const subject = f ? f.yes : c.feature
  return `${subject} ${op === "ge" ? "≥" : op === "lt" ? "<" : "="} ${String(value)}`
}

export function clauseText(k: DmClause, features: Record<string, DmFeature>): string {
  const when = k.when.map((c) => conditionText(c, features)).join("; and ")
  return `${SCALE[k.effect]} (${k.effect}) if ${when}`
}
