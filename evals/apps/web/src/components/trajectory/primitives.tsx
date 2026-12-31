"use client"

import { AlertOctagon, AlertTriangle, CheckCircle2, Info, MinusCircle, XCircle } from "lucide-react"
import type { ReactNode } from "react"

import { Badge } from "@/components/ui/badge"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { CallStatus, Estimate, Severity, Verdict } from "@/lib/api/client"
import { formatEstimate, formatPercent } from "@/lib/format"
import { cn } from "@/lib/utils"

export const SEVERITY_ORDER: Record<Severity, number> = { critical: 0, major: 1, minor: 2, info: 3 }

/** Sort findings-like rows most severe first, then by step position. */
export function bySeverity<T extends { severity: Severity; step_index?: number | null }>(
  rows: readonly T[],
): T[] {
  return [...rows].sort(
    (a, b) =>
      SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity] ||
      (a.step_index ?? Infinity) - (b.step_index ?? Infinity),
  )
}

const SEVERITY_STYLE: Record<Severity, { icon: typeof Info; className: string }> = {
  critical: {
    icon: AlertOctagon,
    className: "border-status-critical/40 bg-status-critical/10 text-status-critical",
  },
  major: { icon: AlertTriangle, className: "border-viz-2/40 bg-viz-2/10 text-viz-2" },
  minor: { icon: Info, className: "border-border text-foreground" },
  info: { icon: Info, className: "border-border text-muted-foreground" },
}

export function SeverityBadge({ severity }: { severity: Severity }) {
  const { icon: Icon, className } = SEVERITY_STYLE[severity]
  return (
    <Badge variant="outline" className={cn("gap-1 font-normal", className)}>
      <Icon className="size-3" aria-hidden />
      {severity}
    </Badge>
  )
}

export function VerdictBadge({ verdict }: { verdict: Verdict }) {
  if (verdict === "pass")
    return (
      <Badge variant="outline" className="gap-1 border-status-good/40 text-status-good">
        <CheckCircle2 className="size-3" aria-hidden />
        pass
      </Badge>
    )
  if (verdict === "fail")
    return (
      <Badge
        variant="outline"
        className="gap-1 border-status-critical/40 bg-status-critical/10 text-status-critical"
      >
        <XCircle className="size-3" aria-hidden />
        fail
      </Badge>
    )
  return (
    <Badge variant="secondary" className="gap-1">
      <MinusCircle className="size-3" aria-hidden />
      {verdict}
    </Badge>
  )
}

const STATUS_LABEL: Record<CallStatus, string> = {
  matched: "matched",
  extra: "extra",
  retry: "retry",
  redundant: "redundant",
  forbidden: "forbidden",
  unknown_tool: "unknown tool",
  wrong_arguments: "wrong args",
  unexpected: "unexpected",
}

const STATUS_HELP: Record<CallStatus, string> = {
  matched: "Aligned to a reference step.",
  extra: "Allowed extra call beyond a step's required count.",
  retry: "Repeat of a call that failed; tolerated.",
  redundant: "Repeat of an already satisfied step with identical arguments.",
  forbidden: "Matches a forbidden-call rule.",
  unknown_tool: "The tool is not declared for this agent.",
  wrong_arguments: "Right tool, but the arguments match no expected step.",
  unexpected: "Declared tool that no step expects.",
}

export function CallStatusBadge({ status }: { status: CallStatus }) {
  const bad = status === "forbidden" || status === "unknown_tool" || status === "wrong_arguments"
  const warn = status === "redundant" || status === "unexpected"
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Badge
          variant="outline"
          className={cn(
            "font-normal",
            status === "matched" && "border-status-good/40 text-status-good",
            bad && "border-status-critical/40 bg-status-critical/10 text-status-critical",
            warn && "border-viz-2/40 text-viz-2",
            (status === "extra" || status === "retry") && "text-muted-foreground",
          )}
        >
          {STATUS_LABEL[status]}
        </Badge>
      </TooltipTrigger>
      <TooltipContent>{STATUS_HELP[status]}</TooltipContent>
    </Tooltip>
  )
}

/** Point estimate with its confidence interval on a fixed 0–100% track. */
export function EstimateBar({
  estimate,
  className,
  tone = "default",
}: {
  estimate: Estimate
  className?: string
  /** "inverse" colours a high value as bad (e.g. false-positive rate). */
  tone?: "default" | "inverse"
}) {
  const { value, lower, upper } = estimate
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <div
          className={cn("relative h-4 w-full min-w-24", className)}
          role="img"
          aria-label={`${formatEstimate(estimate)}, n=${estimate.n}`}
        >
          <div className="absolute inset-x-0 top-1/2 h-px -translate-y-1/2 bg-viz-grid" />
          <div
            className="absolute top-1/2 h-1 -translate-y-1/2 rounded-full bg-viz-1/40"
            style={{ left: `${lower * 100}%`, width: `${Math.max(upper - lower, 0) * 100}%` }}
          />
          <div
            className={cn(
              "absolute top-1/2 size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full ring-2 ring-card",
              tone === "inverse" ? "bg-viz-2" : "bg-viz-1",
            )}
            style={{ left: `${value * 100}%` }}
          />
        </div>
      </TooltipTrigger>
      <TooltipContent>
        <span className="tabular-nums">
          {formatEstimate(estimate)} · {Math.round(estimate.confidence * 100)}% CI (
          {estimate.method}) · n={estimate.n}
        </span>
      </TooltipContent>
    </Tooltip>
  )
}

export function Stat({
  label,
  value,
  hint,
  children,
}: {
  label: string
  value: ReactNode
  hint?: ReactNode
  children?: ReactNode
}) {
  return (
    <div className="rounded-lg border bg-card p-4">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums">{value}</div>
      {children}
      {hint && <div className="mt-1 text-xs text-muted-foreground">{hint}</div>}
    </div>
  )
}

export function EstimateStat({
  label,
  estimate,
  hint,
  tone,
}: {
  label: string
  estimate: Estimate | null | undefined
  hint?: ReactNode
  tone?: "default" | "inverse"
}) {
  if (!estimate) return <Stat label={label} value="—" hint={hint ?? "not applicable"} />
  return (
    <Stat
      label={label}
      value={formatPercent(estimate.value)}
      hint={
        hint ?? (
          <span className="tabular-nums">
            {formatPercent(estimate.lower)}–{formatPercent(estimate.upper)} · n={estimate.n}
          </span>
        )
      }
    >
      <EstimateBar estimate={estimate} tone={tone} className="mt-2" />
    </Stat>
  )
}

export function Json({ value, className }: { value: unknown; className?: string }) {
  return (
    <pre
      className={cn(
        "overflow-x-auto rounded-md bg-muted p-2 font-mono text-[11px] leading-relaxed break-all whitespace-pre-wrap",
        className,
      )}
    >
      {JSON.stringify(value, null, 2)}
    </pre>
  )
}
