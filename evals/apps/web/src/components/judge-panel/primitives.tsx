"use client"

import { FlaskConical } from "lucide-react"

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import type { JpRun } from "@/lib/api/client"
import { cn } from "@/lib/utils"

export { StatTile } from "@/components/chaos-harness/primitives"
export { ScoreChip, SCALE } from "@/components/disagreement-miner/primitives"
export { PassBadge } from "@/components/shadow-eval/primitives"

/** κ, α and other agreement statistics: three decimals; "—" when missing. */
export const fmtK = (v: number | null | undefined) => (v == null ? "—" : v.toFixed(3))

export const fmtSigned = (v: number | null | undefined, digits = 3) =>
  v == null ? "—" : `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(digits)}`

export const fmtPct = (v: number | null | undefined, digits = 0) =>
  v == null ? "—" : `${(v * 100).toFixed(digits)}%`

export const fmtInt = (v: number) => v.toLocaleString("en-US")

export const fmtUsd = (v: number) =>
  v === 0
    ? "$0"
    : new Intl.NumberFormat("en-US", {
        style: "currency",
        currency: "USD",
        maximumSignificantDigits: 3,
      }).format(v)

export const fmtInterval = (
  e: { lower: number; upper: number } | null | undefined,
  fmt: (v: number) => string = (v) => v.toFixed(3),
) => (e ? `[${fmt(e.lower)}, ${fmt(e.upper)}]` : "")

/** Categorical slots for judges, in panel order (validated palette slots 1–3). */
export const JUDGE_COLOURS = ["bg-viz-1", "bg-viz-2", "bg-viz-3"] as const
export const JUDGE_STROKES = ["stroke-viz-1", "stroke-viz-2", "stroke-viz-3"] as const
export const JUDGE_FILLS = ["fill-viz-1", "fill-viz-2", "fill-viz-3"] as const

export function judgeIndex(run: JpRun, judgeId: string) {
  return Math.max(
    0,
    run.judges.findIndex((j) => j.judge.id === judgeId),
  )
}

export function judgeLabel(run: JpRun, judgeId: string) {
  return run.judges.find((j) => j.judge.id === judgeId)?.judge.label ?? judgeId
}

export function JudgeSwatch({ index }: { index: number }) {
  return (
    <span
      aria-hidden
      className={cn("inline-block size-2.5 shrink-0 rounded-full", JUDGE_COLOURS[index % 3])}
    />
  )
}

/** Shown wherever offline results appear. */
export function SimulatedBanner({ compact = false }: { compact?: boolean }) {
  return (
    <Alert>
      <FlaskConical />
      <AlertTitle>Offline panel: simulated judges, simulated experts</AlertTitle>
      {!compact && (
        <AlertDescription>
          Without API keys the panel is three simulated judges, each a stated behavioural model with
          planted biases (one favours the first-shown reply and longer replies, one favours its own
          family&apos;s replies, one is strict and noisy). They are graded against Project 08&apos;s
          simulated expert panel. The numbers show what the pipeline detects and fixes; they
          describe no real model. Live judges need their provider&apos;s key and a spend cap.
        </AlertDescription>
      )}
    </Alert>
  )
}

export function ModeBadge({ mode }: { mode: JpRun["mode"] }) {
  return (
    <Badge variant="outline" className={cn(mode !== "live" && "text-muted-foreground")}>
      {mode === "simulated" ? "simulated" : mode === "live" ? "live" : "mixed"}
    </Badge>
  )
}

export const ROLE_LABEL: Record<string, string> = {
  base: "original",
  variant: "re-drawn variant",
  probe: "padded copy",
}

export const FLAG_LABEL: Record<string, string> = {
  judges_disagree: "judges disagree",
  fewer_than_two_judges: "fewer than two judges",
}

export const ABSTAIN_LABEL: Record<string, string> = {
  own_family: "own family",
  length: "length guard",
}
