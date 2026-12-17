"use client"

import { CheckCircle2, FlaskConical, XCircle } from "lucide-react"

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import type { Estimate } from "@/lib/api/client"
import { formatPercent } from "@/lib/format"
import { cn } from "@/lib/utils"

const sig = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  maximumSignificantDigits: 3,
  minimumSignificantDigits: 2,
})
const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" })

/** Per-task costs are fractions of a cent: keep three significant digits. */
export const fmtCost = (v: number | null | undefined) =>
  v == null ? "—" : v >= 1 ? money.format(v) : sig.format(v)

export const fmtMs = (v: number | null | undefined) =>
  v == null
    ? "—"
    : v >= 10_000
      ? `${(v / 1000).toFixed(1)} s`
      : `${Math.round(v).toLocaleString()} ms`

export const fmtCostCI = (e: Estimate) => `${fmtCost(e.lower)}–${fmtCost(e.upper)}`

export const fmtAcc = (e: Estimate) =>
  `${formatPercent(e.value)} [${formatPercent(e.lower)}, ${formatPercent(e.upper)}]`

/** Shown wherever results from the offline backend appear. */
export function SimulatedBanner({ compact = false }: { compact?: boolean }) {
  return (
    <Alert>
      <FlaskConical />
      <AlertTitle>Simulated sweep: not real model results</AlertTitle>
      {!compact && (
        <AlertDescription>
          No API key is configured, so answers, token counts and latency come from an offline
          behavioural model (its assumptions are on the Cost model tab). The pipeline is real: the
          agent, grader, runner and price book are the ones a live sweep uses. Costs are exact
          price-book arithmetic on the simulated tokens. Use it to check the method, not to choose a
          model.
        </AlertDescription>
      )}
    </Alert>
  )
}

export function BackendBadge({ simulated }: { simulated: boolean }) {
  return simulated ? (
    <Badge variant="secondary">
      <FlaskConical /> simulated
    </Badge>
  ) : (
    <Badge variant="outline">live</Badge>
  )
}

export function ReconBadge({ ok }: { ok: boolean }) {
  const Icon = ok ? CheckCircle2 : XCircle
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 text-xs",
        ok ? "text-status-good" : "text-status-critical",
      )}
    >
      <Icon className="size-3.5" aria-hidden />
      {ok ? "reconciled" : "not reconciled"}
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
