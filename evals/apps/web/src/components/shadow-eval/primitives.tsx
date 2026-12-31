"use client"

import {
  AlertTriangle,
  CheckCircle2,
  CircleDashed,
  FlaskConical,
  OctagonX,
  ShieldAlert,
  XCircle,
} from "lucide-react"

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import type { ShMonitorConfig, ShMonitorState, ShVerdict } from "@/lib/api/client"
import { cn } from "@/lib/utils"

export { StatTile } from "@/components/chaos-harness/primitives"

const sig = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  maximumSignificantDigits: 3,
  minimumSignificantDigits: 2,
})
const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" })

/** Per-request costs are fractions of a cent: keep three significant digits. */
export const fmtCost = (v: number | null | undefined) =>
  v == null ? "—" : v >= 1 ? money.format(v) : sig.format(v)

export const fmtMs = (v: number | null | undefined) =>
  v == null ? "—" : v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`

export const fmtInt = (v: number) => v.toLocaleString("en-US")

/** Δ in percentage points with a sign: "−2.95 pts". */
export const fmtPts = (v: number | null | undefined, digits = 2) =>
  v == null ? "—" : `${v >= 0 ? "+" : "−"}${Math.abs(v * 100).toFixed(digits)} pts`

export const fmtShare = (v: number | null | undefined, digits = 1) =>
  v == null ? "—" : `${(v * 100).toFixed(digits)}%`

/** "10^2.4" for an e-value given as log10. */
export const fmtE = (log10: number) =>
  log10 <= 0
    ? "≤ 1"
    : log10 < 3
      ? (10 ** log10).toFixed(log10 < 1 ? 2 : 0)
      : `10^${log10.toFixed(1)}`

export const fmtP = (p: number) =>
  p >= 0.01 ? p.toFixed(2) : p < 1e-4 ? "< 0.0001" : p.toPrecision(2)

/** How a monitor's estimate reads: Δ for paired metrics, a share for tolerance metrics. */
export function fmtEstimate(cfg: ShMonitorConfig, v: number | null | undefined) {
  return cfg.shape === "paired_difference" ? fmtPts(v) : fmtShare(v)
}

export function fmtInterval(cfg: ShMonitorConfig, lo: number, hi: number) {
  return `[${fmtEstimate(cfg, lo)}, ${fmtEstimate(cfg, hi)}]`
}

/** The decision a monitor can make, in words. */
export function nullHypothesis(cfg: ShMonitorConfig): string {
  if (cfg.shape === "paired_difference") {
    return cfg.margin > 0
      ? `alerts when Δ < −${(cfg.margin * 100).toFixed(1)} pts`
      : "alerts when the shadow is worse (Δ < 0)"
  }
  return `alerts when more than half of requests are over ${(cfg.tolerance * 100).toFixed(0)}% worse`
}

/** Shown wherever offline results appear. */
export function SimulatedBanner({ compact = false }: { compact?: boolean }) {
  return (
    <Alert>
      <FlaskConical />
      <AlertTitle>Offline replay: behaviour planted, latency and cost simulated</AlertTitle>
      {!compact && (
        <AlertDescription>
          Both arms are the real procurement assistant: same tools, same cart backends, same grader.
          Without an API key the model is replaced by a scripted policy, and each version plants a
          known rate of faults, so every alert can be checked against the truth. Latency and cost
          come from a token model priced with the price book. They are labelled simulated, never
          measured.
        </AlertDescription>
      )}
    </Alert>
  )
}

type Decision = ShVerdict["decision"]

export const DECISION: Record<
  Decision,
  { label: string; icon: typeof CheckCircle2; tone: string; variant: "outline" | "destructive" }
> = {
  block: { label: "block", icon: OctagonX, tone: "text-status-critical", variant: "destructive" },
  unsafe_isolation: {
    label: "unsafe isolation",
    icon: ShieldAlert,
    tone: "text-status-critical",
    variant: "destructive",
  },
  investigate: {
    label: "investigate",
    icon: AlertTriangle,
    tone: "text-foreground",
    variant: "outline",
  },
  promote: { label: "promote", icon: CheckCircle2, tone: "text-status-good", variant: "outline" },
  keep_watching: {
    label: "keep watching",
    icon: CircleDashed,
    tone: "text-muted-foreground",
    variant: "outline",
  },
}

export function DecisionBadge({ decision }: { decision: Decision }) {
  const d = DECISION[decision]
  const Icon = d.icon
  return (
    <Badge variant={d.variant} className={cn(d.variant === "outline" && d.tone)}>
      <Icon />
      {d.label}
    </Badge>
  )
}

export function MonitorStatusBadge({ state }: { state: ShMonitorState }) {
  if (state.status === "alert")
    return (
      <Badge variant={state.config.severity === "critical" ? "destructive" : "outline"}>
        <AlertTriangle />
        alert at pair {fmtInt(state.alert_at ?? 0)}
      </Badge>
    )
  if (state.status === "safe")
    return (
      <Badge variant="outline" className="text-status-good">
        <CheckCircle2 />
        safe at pair {fmtInt(state.safe_at ?? 0)}
      </Badge>
    )
  return (
    <Badge variant="outline" className="text-muted-foreground">
      <CircleDashed />
      monitoring
    </Badge>
  )
}

export type Outcome = "win" | "loss" | "tie" | "ungradeable"

export const OUTCOME_LABEL: Record<Outcome, string> = {
  win: "shadow better",
  loss: "shadow worse",
  tie: "same",
  ungradeable: "ungradeable",
}

export function OutcomeBadge({ outcome }: { outcome: Outcome }) {
  if (outcome === "loss")
    return (
      <Badge variant="destructive">
        <XCircle />
        {OUTCOME_LABEL.loss}
      </Badge>
    )
  if (outcome === "win")
    return (
      <Badge variant="outline" className="text-status-good">
        <CheckCircle2 />
        {OUTCOME_LABEL.win}
      </Badge>
    )
  return (
    <Badge variant="outline" className="text-muted-foreground">
      {OUTCOME_LABEL[outcome]}
    </Badge>
  )
}

export function PassMark({ passed }: { passed: boolean | null }) {
  if (passed == null) return <span className="text-xs text-muted-foreground">n/a</span>
  const Icon = passed ? CheckCircle2 : XCircle
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 text-xs",
        passed ? "text-status-good" : "text-status-critical",
      )}
    >
      <Icon className="size-3.5" aria-hidden />
      {passed ? "pass" : "fail"}
    </span>
  )
}

export function PassBadge({ passed }: { passed: boolean }) {
  return (
    <Badge
      variant={passed ? "outline" : "destructive"}
      className={cn(passed && "text-status-good")}
    >
      {passed ? <CheckCircle2 /> : <XCircle />}
      {passed ? "passed" : "failed"}
    </Badge>
  )
}
