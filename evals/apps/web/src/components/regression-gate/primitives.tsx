"use client"

import { AlertTriangle, CheckCircle2, Info, ShieldAlert, ShieldCheck, XCircle } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { GateDecision, GateReason, MetricComparison } from "@/lib/api/client"
import { formatPercent } from "@/lib/format"
import { cn } from "@/lib/utils"

/** Signed percentage points, e.g. "-2.4 pp". Uses a true minus sign for display. */
export function formatPp(delta: number, digits = 1): string {
  const v = delta * 100
  const rounded = Number(v.toFixed(digits))
  if (rounded === 0) return `0.${"0".repeat(digits)} pp`
  return `${rounded > 0 ? "+" : "−"}${Math.abs(rounded).toFixed(digits)} pp`
}

/** A p-value; a bootstrap/exact estimate of 0 only means "below the resolution". */
export function formatP(p: number, resamples = 10_000): string {
  if (p <= 0) return `<${(1 / resamples).toExponential(0)}`
  if (p >= 0.9995) return "1"
  return p < 0.001 ? p.toExponential(1) : p.toFixed(3)
}

export function DecisionBadge({
  decision,
  size = "sm",
}: {
  decision: GateDecision
  size?: "sm" | "lg"
}) {
  const pass = decision === "pass"
  const Icon = pass ? ShieldCheck : ShieldAlert
  return (
    <Badge
      variant="outline"
      className={cn(
        "gap-1 font-semibold uppercase",
        size === "lg" && "h-7 px-3 text-sm",
        pass
          ? "border-status-good/40 bg-status-good/10 text-status-good"
          : "border-status-critical/40 bg-status-critical/10 text-status-critical",
      )}
    >
      <Icon aria-hidden />
      {pass ? "pass" : "blocked"}
    </Badge>
  )
}

const LEVEL = {
  block: { icon: XCircle, className: "text-status-critical", label: "blocks" },
  warn: { icon: AlertTriangle, className: "text-viz-2", label: "warning" },
  info: { icon: Info, className: "text-muted-foreground", label: "info" },
} as const

export function ReasonList({ reasons }: { reasons: readonly GateReason[] }) {
  if (reasons.length === 0)
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <CheckCircle2 className="size-4 text-status-good" aria-hidden />
        Every rule passed with nothing to report.
      </p>
    )
  const order = { block: 0, warn: 1, info: 2 }
  return (
    <ul className="space-y-2">
      {[...reasons]
        .sort((a, b) => order[a.level] - order[b.level])
        .map((r) => {
          const { icon: Icon, className, label } = LEVEL[r.level]
          return (
            <li key={`${r.rule}-${r.message}`} className="flex gap-2 text-sm">
              <Icon className={cn("mt-0.5 size-4 shrink-0", className)} aria-label={label} />
              <span>
                <span className="font-mono text-xs font-medium">{r.rule}</span>{" "}
                <span className="text-muted-foreground">{r.message}</span>
              </span>
            </li>
          )
        })}
    </ul>
  )
}

/**
 * A paired delta with its confidence interval on a symmetric track around 0,
 * with the policy's limit as a dashed marker. The point is red only when the
 * delta is past the limit, so the colour always means "this rule fires".
 */
export function DeltaBar({
  metric,
  limit,
  span = 0.1,
  className,
}: {
  metric: MetricComparison
  /** Max tolerated drop as a positive fraction (e.g. 0.02), if a rule applies. */
  limit?: number
  /** Half-width of the axis as a fraction; grows to fit the interval. */
  span?: number
  className?: string
}) {
  const half = Math.max(
    span,
    Math.abs(metric.delta_lower),
    Math.abs(metric.delta_upper),
    (limit ?? 0) * 1.5,
  )
  const x = (v: number) => `${((v + half) / (2 * half)) * 100}%`
  const breached = limit !== undefined && metric.delta < -limit - 1e-12
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <div
          className={cn("relative h-5 w-full min-w-32", className)}
          role="img"
          aria-label={`change ${formatPp(metric.delta)}, 95% CI ${formatPp(metric.delta_lower)} to ${formatPp(metric.delta_upper)}${limit !== undefined ? `, limit −${(limit * 100).toFixed(1)} pp` : ""}`}
        >
          <div className="absolute inset-x-0 top-1/2 h-px -translate-y-1/2 bg-viz-grid" />
          <div className="absolute inset-y-0.5 w-px bg-viz-axis" style={{ left: x(0) }} />
          {limit !== undefined && (
            <div
              className="absolute inset-y-0 border-l border-dashed border-status-critical/70"
              style={{ left: x(-limit) }}
              data-testid="delta-limit"
            />
          )}
          <div
            className="absolute top-1/2 h-1 -translate-y-1/2 rounded-full bg-viz-1/40"
            style={{
              left: x(metric.delta_lower),
              width: `${(Math.max(metric.delta_upper - metric.delta_lower, 0) / (2 * half)) * 100}%`,
            }}
          />
          <div
            className={cn(
              "absolute top-1/2 size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full ring-2 ring-card",
              breached ? "bg-status-critical" : "bg-viz-1",
            )}
            style={{ left: x(metric.delta) }}
          />
        </div>
      </TooltipTrigger>
      <TooltipContent>
        <span className="tabular-nums">
          {formatPercent(metric.baseline.value)} → {formatPercent(metric.candidate.value)} (
          {formatPp(metric.delta)}) · 95% CI {formatPp(metric.delta_lower)} to{" "}
          {formatPp(metric.delta_upper)}
          {limit !== undefined && ` · limit −${(limit * 100).toFixed(1)} pp`}
        </span>
      </TooltipContent>
    </Tooltip>
  )
}

export function DeltaText({ delta, limit }: { delta: number; limit?: number }) {
  const breached = limit !== undefined && delta < -limit - 1e-12
  return (
    <span
      className={cn(
        "font-medium tabular-nums",
        breached ? "text-status-critical" : delta < 0 ? "text-foreground" : "text-muted-foreground",
      )}
    >
      {formatPp(delta)}
    </span>
  )
}

export function PassFlag({ ok }: { ok: boolean }) {
  return ok ? (
    <span className="inline-flex items-center gap-1 text-status-good">
      <CheckCircle2 className="size-3.5" aria-hidden />
      pass
    </span>
  ) : (
    <span className="inline-flex items-center gap-1 font-medium text-status-critical">
      <XCircle className="size-3.5" aria-hidden />
      fail
    </span>
  )
}
