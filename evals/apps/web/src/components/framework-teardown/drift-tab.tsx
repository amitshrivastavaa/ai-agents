"use client"

import { useState } from "react"

import { EmptyState } from "@/components/app/query-state"
import { Field } from "@/components/redteam-fuzzer/fields"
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
import type { FtDriftCurve, FtOverview, FtStudy } from "@/lib/api/client"
import { cn } from "@/lib/utils"

import { armLabel, envLabel, fmtPct, fmtPts, REFERENCE } from "./primitives"

/** Colour follows the arm, never its rank: fixed slots for the three drift arms. */
const ARM_SLOT: Record<string, { stroke: string; fill: string; bg: string }> = {
  lg_default: { stroke: "stroke-viz-1", fill: "fill-viz-1", bg: "bg-viz-1" },
  lg_notrim: { stroke: "stroke-viz-2", fill: "fill-viz-2", bg: "bg-viz-2" },
  reference: { stroke: "stroke-viz-3", fill: "fill-viz-3", bg: "bg-viz-3" },
}
const ARMS = ["lg_default", "lg_notrim", "reference"] as const

type Metric = "retained" | "facts" | "placeholder"
const METRICS: { value: Metric; label: string }[] = [
  { value: "retained", label: "Constraint retained" },
  { value: "facts", label: "Facts retained (mean share)" },
  { value: "placeholder", label: "Placeholder answer" },
]

interface Pt {
  length: number
  value: number | null
  lower?: number | null
  upper?: number | null
  n: number
}

function points(c: FtDriftCurve, metric: Metric): Pt[] {
  return c.points.map((p) =>
    metric === "facts"
      ? { length: p.length, value: p.facts_retained, n: p.retained.n }
      : {
          length: p.length,
          value: (metric === "retained" ? p.retained : p.placeholder).value,
          lower: (metric === "retained" ? p.retained : p.placeholder).lower,
          upper: (metric === "retained" ? p.retained : p.placeholder).upper,
          n: p.retained.n,
        },
  )
}

export function DriftTab({ study, overview }: { study: FtStudy; overview: FtOverview }) {
  const curves = study.analysis.drift
  const envs = (study.spec.envs ?? []).filter((e) => curves.some((c) => c.env === e))
  const [env, setEnv] = useState(
    envs.includes(study.analysis.primary_env) ? study.analysis.primary_env : envs[0],
  )
  const [metric, setMetric] = useState<Metric>("retained")
  const [table, setTable] = useState(false)
  if (!curves.length || !env)
    return (
      <EmptyState title="No drift episodes in this study">
        H1 needs the <code>drift</code> probe and at least one framework version.
      </EmptyState>
    )
  const shown = curves.filter((c) => c.env === env || c.env === REFERENCE)
  const shapes = [...new Set(shown.map((c) => c.shape))]
  const lengths = [...new Set(shown.flatMap((c) => c.points.map((p) => p.length)))].sort(
    (a, b) => a - b,
  )
  const arms = ARMS.filter((a) => shown.some((c) => c.arm === a))
  return (
    <Card>
      <CardHeader className="space-y-3">
        <div className="space-y-1.5">
          <CardTitle>Retention against tool-run length</CardTitle>
          <CardDescription className="max-w-4xl">
            A constraint is stated once, at the start; the agent then runs L tool steps that push
            the context past the summarization trigger. With the default trim, the summarizer sees
            only the last 4,000 tokens, so the constraint falls out of the summary. The x-axis is
            logarithmic (each step doubles L). Slopes are per doubling, from ordinary least squares
            on log₂ L with a bootstrap interval.
          </CardDescription>
        </div>
        <div className="flex flex-wrap items-end gap-3">
          <Field
            label="Version"
            value={env}
            onChange={setEnv}
            options={envs.map((e) => ({ value: e, label: envLabel(e) }))}
          />
          <Field
            label="Outcome"
            value={metric}
            onChange={(v) => setMetric(v as Metric)}
            width="w-60"
            options={METRICS}
          />
          <Button
            variant="outline"
            size="sm"
            className="ml-auto"
            aria-pressed={table}
            onClick={() => setTable((v) => !v)}
          >
            {table ? "Show chart" : "Show table"}
          </Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
          {arms.map((a) => (
            <span key={a} className="flex items-center gap-1.5">
              <span className={cn("h-0.5 w-4 rounded", ARM_SLOT[a].bg)} />
              {armLabel(overview, "drift", a)}
            </span>
          ))}
          {metric !== "facts" && <span>whiskers: 95% Wilson interval</span>}
        </div>
        {table ? (
          <DriftTable curves={shown} metric={metric} overview={overview} />
        ) : (
          <div className="grid gap-4 md:grid-cols-2">
            {shapes.map((shape) => (
              <DriftPanel
                key={shape}
                shape={shape}
                lengths={lengths}
                curves={shown.filter((c) => c.shape === shape)}
                metric={metric}
                overview={overview}
              />
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  )
}

const W = 420
const H = 240
const M = { top: 16, right: 16, bottom: 36, left: 44 }

function DriftPanel({
  shape,
  lengths,
  curves,
  metric,
  overview,
}: {
  shape: string
  lengths: number[]
  curves: FtDriftCurve[]
  metric: Metric
  overview: FtOverview
}) {
  const x = (l: number) => {
    const lo = Math.log2(lengths[0])
    const hi = Math.log2(lengths[lengths.length - 1])
    return M.left + 16 + ((Math.log2(l) - lo) / (hi - lo || 1)) * (W - M.left - M.right - 28)
  }
  const y = (v: number) => M.top + (1 - v) * (H - M.top - M.bottom)
  const metricLabel = METRICS.find((m) => m.value === metric)!.label
  // Arms that share a point are dodged sideways so neither hides the other.
  const dodge = (arm: string) => (ARMS.indexOf(arm as (typeof ARMS)[number]) - 1) * 6
  return (
    <figure className="space-y-1">
      <figcaption className="text-sm font-medium capitalize">{shape} runs</figcaption>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="w-full"
        role="img"
        aria-label={`${metricLabel} by tool-run length, ${shape} runs, per arm`}
      >
        {[0, 0.25, 0.5, 0.75, 1].map((t) => (
          <g key={t}>
            <line
              x1={M.left}
              x2={W - M.right}
              y1={y(t)}
              y2={y(t)}
              className={t === 0 ? "stroke-viz-axis" : "stroke-viz-grid"}
            />
            <text
              x={M.left - 6}
              y={y(t)}
              dy="0.32em"
              textAnchor="end"
              className="fill-muted-foreground text-[10px] tabular-nums"
            >
              {fmtPct(t)}
            </text>
          </g>
        ))}
        {lengths.map((l) => (
          <text
            key={l}
            x={x(l)}
            y={H - M.bottom + 16}
            textAnchor="middle"
            className="fill-muted-foreground text-[10px] tabular-nums"
          >
            {l}
          </text>
        ))}
        <text
          x={(M.left + W - M.right) / 2}
          y={H - 4}
          textAnchor="middle"
          className="fill-muted-foreground text-[10px]"
        >
          tool steps (L, log scale)
        </text>
        {curves.map((c) => {
          const slot = ARM_SLOT[c.arm] ?? ARM_SLOT.reference
          const pts = points(c, metric).filter((p) => p.value != null)
          const dx = dodge(c.arm)
          return (
            <g key={`${c.arm}-${c.env}`}>
              <polyline
                fill="none"
                strokeWidth={2}
                strokeLinejoin="round"
                className={slot.stroke}
                points={pts.map((p) => `${x(p.length) + dx},${y(p.value!)}`).join(" ")}
              />
              {pts.map((p) => (
                <Tooltip key={p.length}>
                  <TooltipTrigger asChild>
                    <g tabIndex={0} className="outline-none">
                      {p.lower != null && p.upper != null && (
                        <line
                          x1={x(p.length) + dx}
                          x2={x(p.length) + dx}
                          y1={y(p.lower)}
                          y2={y(p.upper)}
                          strokeWidth={1.5}
                          className={cn(slot.stroke, "opacity-60")}
                        />
                      )}
                      <circle
                        cx={x(p.length) + dx}
                        cy={y(p.value!)}
                        r={4}
                        strokeWidth={2}
                        className={cn(slot.fill, "stroke-background")}
                      />
                      <rect
                        x={x(p.length) + dx - 9}
                        y={M.top}
                        width={18}
                        height={H - M.top - M.bottom}
                        className="fill-transparent"
                      />
                    </g>
                  </TooltipTrigger>
                  <TooltipContent className="text-xs">
                    <div className="font-medium">{armLabel(overview, "drift", c.arm)}</div>
                    <div>
                      L = {p.length}: {metricLabel.toLowerCase()} {fmtPct(p.value, 0)}
                      {p.lower != null &&
                        p.upper != null &&
                        ` [${fmtPct(p.lower)}, ${fmtPct(p.upper)}]`}
                    </div>
                    <div className="text-muted-foreground">n = {p.n}</div>
                  </TooltipContent>
                </Tooltip>
              ))}
            </g>
          )
        })}
      </svg>
    </figure>
  )
}

function DriftTable({
  curves,
  metric,
  overview,
}: {
  curves: FtDriftCurve[]
  metric: Metric
  overview: FtOverview
}) {
  return (
    <div className="w-0 min-w-full overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Shape</TableHead>
            <TableHead>Arm</TableHead>
            {curves[0]?.points.map((p) => (
              <TableHead key={p.length} className="text-right">
                L = {p.length}
              </TableHead>
            ))}
            <TableHead className="text-right">Slope per doubling</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {curves.map((c) => (
            <TableRow key={`${c.shape}-${c.arm}-${c.env}`}>
              <TableCell className="capitalize">{c.shape}</TableCell>
              <TableCell>{armLabel(overview, "drift", c.arm)}</TableCell>
              {points(c, metric).map((p) => (
                <TableCell key={p.length} className="text-right tabular-nums">
                  {fmtPct(p.value)}
                  <span className="ml-1 text-xs text-muted-foreground">n={p.n}</span>
                </TableCell>
              ))}
              <TableCell className="text-right whitespace-nowrap tabular-nums">
                {c.slope
                  ? `${fmtPts(c.slope.value)} [${fmtPts(c.slope.lower)}, ${fmtPts(c.slope.upper)}]`
                  : "—"}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}
