"use client"

import { Bell, Info } from "lucide-react"
import { useState } from "react"

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { ShArmStats, ShExperiment, ShMonitorState } from "@/lib/api/client"
import { formatDateTime, formatEstimate } from "@/lib/format"
import { cn } from "@/lib/utils"

import { MonitorChart } from "./monitor-chart"
import {
  DECISION,
  DecisionBadge,
  fmtCost,
  fmtE,
  fmtEstimate,
  fmtInt,
  fmtInterval,
  fmtMs,
  fmtP,
  fmtPts,
  MonitorStatusBadge,
  nullHypothesis,
  SimulatedBanner,
  StatTile,
} from "./primitives"

const STATUS_LABEL: Record<string, string> = {
  completed: "ran to the end of the traffic",
  stopped_on_alert: "stopped on a critical alert",
  stopped_on_budget: "stopped at the shadow spend cap",
  max_pairs: "stopped at the pair limit",
}

export function VerdictBanner({ exp }: { exp: ShExperiment }) {
  const v = exp.verdict
  const d = DECISION[v.decision]
  const Icon = d.icon
  const critical = v.decision === "block" || v.decision === "unsafe_isolation"
  return (
    <Alert variant={critical ? "destructive" : "default"}>
      <Icon className={cn(!critical && d.tone)} />
      <AlertTitle className="flex flex-wrap items-center gap-2">
        {v.headline} <DecisionBadge decision={v.decision} />
      </AlertTitle>
      <AlertDescription>
        <p>
          {exp.prod_version.id} (production) vs {exp.candidate_version.id} (shadow) ·{" "}
          {fmtInt(exp.pairs)} pairs from {fmtInt(exp.requests_seen)} requests ·{" "}
          {STATUS_LABEL[exp.status] ?? exp.status} · {formatDateTime(exp.created_at)}
        </p>
        {v.reasons.length > 0 && (
          <ul className="mt-1 list-disc space-y-0.5 pl-5">
            {v.reasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        )}
      </AlertDescription>
    </Alert>
  )
}

function MonitorCard({
  state,
  selected,
  onSelect,
}: {
  state: ShMonitorState
  selected: boolean
  onSelect: () => void
}) {
  const c = state.config
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-pressed={selected}
      className={cn(
        "rounded-lg border p-3 text-left transition-colors hover:bg-muted/50 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
        selected && "border-foreground/40 bg-muted/60",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm font-medium">{c.label}</span>
        <span className="text-[11px] text-muted-foreground">
          {c.role} · α {c.alpha}
        </span>
      </div>
      <div className="mt-1 text-xl font-semibold tabular-nums">
        {fmtEstimate(c, state.estimate)}
      </div>
      <div className="text-xs text-muted-foreground tabular-nums">
        CS {fmtInterval(c, state.lower, state.upper)} · e {fmtE(state.e_value_log10)}
      </div>
      <div className="mt-2">
        <MonitorStatusBadge state={state} />
      </div>
    </button>
  )
}

function ArmsTable({ arms }: { arms: Record<string, ShArmStats> }) {
  const rows = (["prod", "shadow"] as const).map((k) => [k, arms[k]] as const)
  return (
    <div className="w-0 min-w-full overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Arm</TableHead>
            <TableHead>Version</TableHead>
            <TableHead className="text-right">Runs</TableHead>
            <TableHead className="text-right">Task success [95% CI]</TableHead>
            <TableHead className="text-right">Did not finish</TableHead>
            <TableHead className="text-right">Latency p50 / p95</TableHead>
            <TableHead className="text-right">Cost / request</TableHead>
            <TableHead>Telemetry</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map(([k, a]) => (
            <TableRow key={k}>
              <TableCell className="font-medium">
                {k === "prod" ? "production" : "shadow"}
              </TableCell>
              <TableCell className="font-mono text-xs">{a.version}</TableCell>
              <TableCell className="text-right tabular-nums">{fmtInt(a.runs)}</TableCell>
              <TableCell className="text-right tabular-nums">
                {formatEstimate(a.pass_rate)}
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {formatEstimate(a.error_rate)}
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {fmtMs(a.latency_p50_ms)} / {fmtMs(a.latency_p95_ms)}
              </TableCell>
              <TableCell className="text-right tabular-nums">{fmtCost(a.mean_cost_usd)}</TableCell>
              <TableCell>
                <Badge variant={a.telemetry === "measured" ? "outline" : "secondary"}>
                  {a.telemetry}
                </Badge>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

export function MonitorTab({ exp }: { exp: ShExperiment }) {
  const firstAlert = exp.monitors.find((m) => m.status === "alert")?.config.metric
  const [metric, setMetric] = useState<string>(firstAlert ?? "quality")
  const state = exp.monitors.find((m) => m.config.metric === metric) ?? exp.monitors[0]
  const simulated = exp.arms.shadow.telemetry === "simulated"
  const o = exp.outcomes
  const gap = exp.arms.shadow.pass_rate.value - exp.arms.prod.pass_rate.value

  return (
    <div className="space-y-4">
      <VerdictBanner exp={exp} />
      {simulated && <SimulatedBanner compact />}

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <StatTile
          label="Paired requests"
          value={fmtInt(exp.pairs)}
          help={`Requests the router mirrored to the shadow (${(exp.routing.rate * 100).toFixed(1)}% of ${exp.routing.unit}s), each answered by both arms.`}
        />
        <StatTile
          label="Shadow better / worse"
          value={`${fmtInt(o.win ?? 0)} / ${fmtInt(o.loss ?? 0)}`}
          help={`Pairs where exactly one arm passed the online grader. ${fmtInt(o.tie ?? 0)} pairs agree; ${fmtInt(o.ungradeable ?? 0)} were outside the grader's request grammar.`}
        />
        <StatTile
          label="Task-success gap"
          value={fmtPts(gap)}
          help="Shadow pass rate minus production pass rate over every pair (point estimate; the monitor below gives the anytime-valid interval)."
        />
        <StatTile
          label="Isolation"
          value={
            exp.isolation.violation_count === 0
              ? "clean"
              : `${exp.isolation.violation_count} writes`
          }
          help={`${fmtInt(exp.isolation.shadow_runs_audited)} shadow runs audited against production's write journal. Any shadow write to production voids the experiment.`}
        />
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Sequential monitors</CardTitle>
          <CardDescription className="max-w-3xl">
            Each metric has its own anytime-valid test, so the dashboard can be watched after every
            pair without inflating false alarms; the α budgets add up to a family-wise{" "}
            {exp.spec.monitors
              ? (
                  exp.spec.monitors.quality_alpha +
                  exp.spec.monitors.errors_alpha +
                  exp.spec.monitors.judge_alpha +
                  exp.spec.monitors.latency_alpha +
                  exp.spec.monitors.cost_alpha
                ).toFixed(2)
              : "0.05"}
            . Pick a metric to see its history.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
            {exp.monitors.map((m) => (
              <MonitorCard
                key={m.config.metric}
                state={m}
                selected={m.config.metric === state.config.metric}
                onSelect={() => setMetric(m.config.metric)}
              />
            ))}
          </div>
          <div className="rounded-lg border p-4">
            <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
              <div>
                <div className="font-medium">{state.config.label}</div>
                <p className="text-sm text-muted-foreground">
                  {state.config.description} The test {nullHypothesis(state.config)} at one-sided α{" "}
                  {state.config.alpha}; anytime-valid p {fmtP(state.p_value)}.
                </p>
              </div>
              <MonitorStatusBadge state={state} />
            </div>
            <MonitorChart key={state.config.metric} state={state} />
            <p className="mt-3 flex gap-2 text-xs text-muted-foreground">
              <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden />
              The alert comes from the betting test (bottom chart): it fires when the evidence
              reaches 1/α. The band is a separate confidence sequence for the size of the effect. It
              is more conservative than the test, so an alert can fire while the band still touches
              the no-regression line.
            </p>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Bell className="size-4" aria-hidden /> Alerts
          </CardTitle>
          <CardDescription>
            Raised once per metric, at the pair where the test crossed its line, and sent to every
            configured sink. A failing sink is recorded; it never stops the experiment.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {exp.alerts.length === 0 ? (
            <p className="text-sm text-muted-foreground">No alerts.</p>
          ) : (
            <ul className="space-y-3">
              {exp.alerts.map((a) => (
                <li key={a.id} className="rounded-lg border p-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant={a.severity === "critical" ? "destructive" : "outline"}>
                      {a.severity}
                    </Badge>
                    <span className="font-medium">{a.label}</span>
                    <span className="text-xs text-muted-foreground">
                      {a.kind.replace("_", " ")} · pair {fmtInt(a.pair_index)}
                      {a.traffic_time && ` · traffic time ${formatDateTime(a.traffic_time)}`}
                    </span>
                  </div>
                  <p className="mt-1 text-sm">{a.message}</p>
                  {(a.deliveries ?? []).length > 0 && (
                    <p className="mt-1 text-xs text-muted-foreground">
                      Delivered:{" "}
                      {(a.deliveries ?? [])
                        .map((d) => `${d.sink} ${d.ok ? "ok" : `failed (${d.detail})`}`)
                        .join(" · ")}
                    </p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Arms</CardTitle>
          <CardDescription>
            Both arms see the same requests and the same cart state (the shadow works on a fork).
            Latency and cost are {simulated ? "simulated from a token model" : "measured"}.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <ArmsTable arms={exp.arms} />
        </CardContent>
      </Card>
    </div>
  )
}
