"use client"

/**
 * The calibration study: how often each stopping rule raises a false alarm
 * on A/A traffic (left) and how fast it catches a real regression (right),
 * when the dashboard is watched continuously.
 *
 * Four rules, so four series: viz-1..3 for the three that peek, each with its
 * own dash and marker, and a neutral dashed line for the fixed-horizon test
 * (it only looks once, at the end). Legend, direct labels at line ends,
 * per-point tooltips and a table view.
 */
import { Loader2, Play, Table2 } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { ALL, Field } from "@/components/redteam-fuzzer/fields"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { ShCalibration, ShExperimentSummary } from "@/lib/api/client"
import { formatDateTime } from "@/lib/format"
import { useRunCalibration, useShadowCalibration } from "@/lib/api/shadow-eval"

import { niceTicks } from "./monitor-chart"
import { fmtInt, fmtShare, PassBadge } from "./primitives"

export const METHOD_STYLE: Record<
  string,
  { label: string; stroke: string; dash?: string; swatch: string }
> = {
  betting: { label: "betting (alerts)", stroke: "var(--viz-1)", swatch: "bg-viz-1" },
  msprt: { label: "mSPRT", stroke: "var(--viz-2)", dash: "6 4", swatch: "bg-viz-2" },
  naive_peeking: {
    label: "naive peeking",
    stroke: "var(--viz-3)",
    dash: "2 3",
    swatch: "bg-viz-3",
  },
  fixed_horizon: {
    label: "fixed horizon",
    stroke: "var(--muted-foreground)",
    dash: "10 4",
    swatch: "bg-muted-foreground",
  },
}
const ORDER = ["betting", "msprt", "naive_peeking", "fixed_horizon"] as const
const H = 200

function Swatch({ method }: { method: string }) {
  const s = METHOD_STYLE[method]
  return (
    <svg width="22" height="10" aria-hidden className="shrink-0">
      <line
        x1="1"
        x2="21"
        y1="5"
        y2="5"
        stroke={s.stroke}
        strokeWidth="2"
        strokeDasharray={s.dash}
      />
    </svg>
  )
}

/**
 * Places the end-of-line labels: each sits at its line's last value, nudged so
 * neighbours keep `gap` (in % of the plot height) apart and none leaves the plot.
 */
export function endLabels(
  ends: readonly { m: string; v: number }[],
  y: (v: number) => number,
  gap = 7,
): { m: string; v: number; top: number }[] {
  const out: { m: string; v: number; top: number }[] = []
  for (const e of [...ends].sort((a, b) => b.v - a.v)) {
    const prev = out.length ? out[out.length - 1].top : -Infinity
    out.push({ ...e, top: Math.max(y(e.v), prev + gap) })
  }
  let floor = 100
  for (let i = out.length - 1; i >= 0; i--) {
    out[i] = { ...out[i], top: Math.min(out[i].top, floor) }
    floor = out[i].top - gap
  }
  return out
}

export function CurveChart({
  title,
  curves,
  suffix,
  nPairs,
  reference,
  referenceLabel,
}: {
  title: string
  curves: Record<string, number[][]>
  suffix: "" | ":reg"
  nPairs: number
  reference?: number
  referenceLabel?: string
}) {
  const series = ORDER.filter((m) => curves[m + suffix]?.length)
  const yMax = Math.min(
    1,
    Math.max(reference ?? 0, ...series.flatMap((m) => curves[m + suffix].map(([, v]) => v))) *
      1.15 || 0.05,
  )
  const x = (n: number) => (n / nPairs) * 100
  const y = (v: number) => (1 - v / yMax) * 100
  const ticks = niceTicks(0, yMax, 4)
  const summary =
    `${title}: ` +
    series
      .map((m) => {
        const pts = curves[m + suffix]
        return `${METHOD_STYLE[m].label} ${fmtShare(pts[pts.length - 1][1])} by pair ${fmtInt(nPairs)}`
      })
      .join("; ")
  return (
    <div>
      <div className="mb-1 text-xs font-medium text-muted-foreground">{title}</div>
      <div className="grid grid-cols-[2.75rem_1fr_6.5rem] gap-x-2">
        <div
          className="relative text-[11px] text-muted-foreground tabular-nums"
          style={{ height: H }}
          aria-hidden
        >
          {ticks.map((t) => (
            <span key={t} className="absolute right-0 -translate-y-1/2" style={{ top: `${y(t)}%` }}>
              {fmtShare(t, t < 0.1 ? 1 : 0)}
            </span>
          ))}
        </div>
        <div className="relative" style={{ height: H }} role="img" aria-label={summary}>
          <svg
            className="absolute inset-0 size-full overflow-visible"
            viewBox="0 0 100 100"
            preserveAspectRatio="none"
            aria-hidden
          >
            {ticks.map((t) => (
              <line
                key={t}
                x1="0"
                x2="100"
                y1={y(t)}
                y2={y(t)}
                stroke="var(--viz-grid)"
                vectorEffect="non-scaling-stroke"
              />
            ))}
            {reference != null && (
              <line
                x1="0"
                x2="100"
                y1={y(reference)}
                y2={y(reference)}
                stroke="var(--status-critical)"
                strokeDasharray="3 3"
                vectorEffect="non-scaling-stroke"
              />
            )}
            {series.map((m) => {
              const s = METHOD_STYLE[m]
              return (
                <polyline
                  key={m}
                  points={curves[m + suffix].map(([n, v]) => `${x(n)},${y(v)}`).join(" ")}
                  fill="none"
                  stroke={s.stroke}
                  strokeWidth="2"
                  strokeDasharray={s.dash}
                  vectorEffect="non-scaling-stroke"
                />
              )
            })}
          </svg>
          {series.map((m) =>
            curves[m + suffix]
              .filter((_, i, a) => i % Math.ceil(a.length / 12) === 0 || i === a.length - 1)
              .map(([n, v]) => (
                <Tooltip key={`${m}-${n}`}>
                  <TooltipTrigger asChild>
                    <button
                      type="button"
                      className="absolute size-3 -translate-x-1/2 -translate-y-1/2 rounded-full opacity-0 hover:opacity-100 focus-visible:opacity-100"
                      style={{
                        left: `${x(n)}%`,
                        top: `${y(v)}%`,
                        background: METHOD_STYLE[m].stroke,
                        boxShadow: "0 0 0 2px var(--background)",
                      }}
                      aria-label={`${METHOD_STYLE[m].label}: ${fmtShare(v)} of replicates by pair ${fmtInt(n)}`}
                    />
                  </TooltipTrigger>
                  <TooltipContent className="text-xs">
                    {METHOD_STYLE[m].label}: {fmtShare(v)} of replicates alarmed by pair {fmtInt(n)}
                  </TooltipContent>
                </Tooltip>
              )),
          )}
          {reference != null && referenceLabel && (
            <span
              className="absolute left-[45%] -translate-y-full text-[11px] text-status-critical"
              style={{ top: `${y(reference)}%` }}
            >
              {referenceLabel}
            </span>
          )}
        </div>
        <div className="relative text-[11px]" style={{ height: H }} aria-hidden>
          {endLabels(
            series.map((m) => {
              const pts = curves[m + suffix]
              return { m, v: pts[pts.length - 1][1] }
            }),
            y,
          ).map(({ m, v, top }) => (
            <span
              key={m}
              className="absolute left-0 -translate-y-1/2 whitespace-nowrap text-muted-foreground"
              style={{ top: `${Math.min(top, 100)}%` }}
            >
              {METHOD_STYLE[m].label.split(" (")[0]} {fmtShare(v)}
            </span>
          ))}
        </div>
      </div>
      <div
        className="relative mr-[7rem] ml-[3.25rem] h-5 text-[11px] text-muted-foreground tabular-nums"
        aria-hidden
      >
        {niceTicks(0, nPairs, 4).map((t) => (
          <span key={t} className="absolute -translate-x-1/2" style={{ left: `${x(t)}%` }}>
            {fmtInt(t)}
          </span>
        ))}
      </div>
      <div className="mr-[7rem] text-center text-[11px] text-muted-foreground">pairs observed</div>
    </div>
  )
}

function MethodsTable({ cal }: { cal: ShCalibration }) {
  return (
    <div className="w-0 min-w-full overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Rule</TableHead>
            <TableHead>Anytime-valid?</TableHead>
            <TableHead className="text-right">False alarms (A/A) [95% CI]</TableHead>
            <TableHead>Consistent with α</TableHead>
            <TableHead className="text-right">Detected</TableHead>
            <TableHead className="text-right">Pairs to detect (median / p90)</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {cal.methods.map((m) => (
            <TableRow key={m.method}>
              <TableCell>
                <span className="inline-flex items-center gap-2">
                  <Swatch method={m.method} />
                  {m.label}
                </span>
              </TableCell>
              <TableCell className="max-w-xs text-xs whitespace-normal">
                {m.anytime_valid}
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {fmtShare(m.false_alarm.value)} [{fmtShare(m.false_alarm.lower)},{" "}
                {fmtShare(m.false_alarm.upper)}]
              </TableCell>
              <TableCell>
                <PassBadge passed={m.false_alarm_within_alpha} />
                <span className="sr-only">
                  {m.false_alarm_within_alpha
                    ? " (the interval reaches α or below)"
                    : " (the whole interval is above α)"}
                </span>
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {fmtShare(m.detection.value)}
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {m.median_pairs_to_detect != null
                  ? fmtInt(Math.round(m.median_pairs_to_detect))
                  : "—"}{" "}
                / {m.p90_pairs_to_detect != null ? fmtInt(Math.round(m.p90_pairs_to_detect)) : "—"}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

function Launcher({ experiments }: { experiments: readonly ShExperimentSummary[] }) {
  const run = useRunCalibration()
  const [replicates, setReplicates] = useState("1000")
  const [pairs, setPairs] = useState("5000")
  const [alpha, setAlpha] = useState("0.02")
  const [aa, setAa] = useState(ALL)
  const [reg, setReg] = useState(ALL)
  const options = [
    { value: ALL, label: "Defaults" },
    ...experiments.map((e) => ({
      value: e.id,
      label: `${e.candidate_version} · ${fmtInt(e.pairs)} pairs · ${e.id}`,
    })),
  ]
  return (
    <div className="flex flex-wrap items-end gap-3">
      <Field
        label="Replicates"
        value={replicates}
        onChange={setReplicates}
        width="w-28"
        options={["200", "1000", "2000"].map((v) => ({ value: v, label: v }))}
      />
      <Field
        label="Pairs per replicate"
        value={pairs}
        onChange={setPairs}
        width="w-32"
        options={["2000", "5000", "10000"].map((v) => ({ value: v, label: fmtInt(Number(v)) }))}
      />
      <Field
        label="α"
        value={alpha}
        onChange={setAlpha}
        width="w-24"
        options={["0.01", "0.02", "0.05"].map((v) => ({ value: v, label: v }))}
      />
      <Field label="A/A noise from" value={aa} onChange={setAa} width="w-72" options={options} />
      <Field label="Regression from" value={reg} onChange={setReg} width="w-72" options={options} />
      <Button
        onClick={() =>
          run.mutate(
            {
              replicates: Number(replicates),
              n_pairs: Number(pairs),
              alpha: Number(alpha),
              look_every: 50,
              seed: 7,
              from_aa: aa === ALL ? null : aa,
              from_regression: reg === ALL ? null : reg,
            },
            { onError: (e) => toast.error(e.message) },
          )
        }
        disabled={run.isPending}
      >
        {run.isPending ? <Loader2 className="animate-spin" /> : <Play />}
        {run.isPending ? "Running…" : "Run study"}
      </Button>
    </div>
  )
}

export function CalibrationTab({ experiments }: { experiments: readonly ShExperimentSummary[] }) {
  const cal = useShadowCalibration()
  const [table, setTable] = useState(false)
  return (
    <Card>
      <CardHeader>
        <CardTitle>Calibration: why the dashboard can be watched continuously</CardTitle>
        <CardDescription className="max-w-3xl">
          Simulated paired outcomes with the discordance measured on real experiments. Under A/A (no
          difference) any alarm is false; under the regression every replicate should alarm.
          Re-running a fixed-sample test after every 50 pairs (naive peeking) inflates false alarms
          well past α. The betting test that raises alerts stays within α however often you look.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <Launcher experiments={experiments} />
        {cal.isPending ? (
          <TableSkeleton rows={6} />
        ) : cal.error ? (
          <QueryError error={cal.error} title="Could not load the calibration study" />
        ) : !cal.data ? (
          <EmptyState title="No calibration study yet">
            Run one here or with <code>uv run shadow-eval calibrate --save</code>.
          </EmptyState>
        ) : (
          <div className="space-y-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1 text-sm text-muted-foreground">
                <p>
                  {fmtInt(cal.data.spec.replicates)} replicates × {fmtInt(cal.data.spec.n_pairs)}{" "}
                  pairs at α = {cal.data.spec.alpha}; regression Δ{" "}
                  {((cal.data.spec.p_win - cal.data.spec.p_loss) * 100).toFixed(2)} pts;{" "}
                  {cal.data.spec.source} · {formatDateTime(cal.data.created_at)}
                </p>
                <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs" aria-label="Legend">
                  {ORDER.map((m) => (
                    <li key={m} className="inline-flex items-center gap-1.5">
                      <Swatch method={m} /> {METHOD_STYLE[m].label}
                    </li>
                  ))}
                  <li className="inline-flex items-center gap-1.5">
                    <span
                      className="w-4 border-t border-dashed border-status-critical"
                      aria-hidden
                    />
                    α
                  </li>
                </ul>
              </div>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setTable((t) => !t)}
                aria-pressed={table}
              >
                <Table2 />
                {table ? "Charts" : "Table"}
                <span className="sr-only"> view of the calibration study</span>
              </Button>
            </div>
            {table ? (
              <MethodsTable cal={cal.data} />
            ) : (
              <>
                <div className="grid gap-6 xl:grid-cols-2">
                  <CurveChart
                    title="A/A: share of replicates with a false alarm so far"
                    curves={cal.data.curves}
                    suffix=""
                    nPairs={cal.data.spec.n_pairs}
                    reference={cal.data.spec.alpha}
                    referenceLabel={`α = ${cal.data.spec.alpha}`}
                  />
                  <CurveChart
                    title="Regression: share of replicates that have alerted so far"
                    curves={cal.data.curves}
                    suffix=":reg"
                    nPairs={cal.data.spec.n_pairs}
                  />
                </div>
                <MethodsTable cal={cal.data} />
              </>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  )
}
