"use client"

import { useState } from "react"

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
import type { JpReliabilityBin, JpRun } from "@/lib/api/client"

import { niceTicks } from "./interval-chart"
import { fmtK, fmtPct, fmtSigned } from "./primitives"

const W = 340
const H = 260
const M = { l: 44, r: 12, t: 12, b: 40 }
const iw = W - M.l - M.r
const ih = H - M.t - M.b

function Axes({
  x,
  y,
  xTicks,
  yTicks,
  xLabel,
  yLabel,
  fx,
  fy,
}: {
  x: (v: number) => number
  y: (v: number) => number
  xTicks: number[]
  yTicks: number[]
  xLabel: string
  yLabel: string
  fx: (v: number) => string
  fy: (v: number) => string
}) {
  return (
    <g className="text-[10px]">
      {yTicks.map((t) => (
        <g key={`y${t}`}>
          <line x1={M.l} x2={W - M.r} y1={y(t)} y2={y(t)} className="stroke-viz-grid" />
          <text x={M.l - 6} y={y(t)} dy="0.32em" textAnchor="end" className="fill-muted-foreground">
            {fy(t)}
          </text>
        </g>
      ))}
      {xTicks.map((t) => (
        <text
          key={`x${t}`}
          x={x(t)}
          y={H - M.b + 14}
          textAnchor="middle"
          className="fill-muted-foreground"
        >
          {fx(t)}
        </text>
      ))}
      <line x1={M.l} x2={W - M.r} y1={H - M.b} y2={H - M.b} className="stroke-viz-axis" />
      <text x={M.l + iw / 2} y={H - 6} textAnchor="middle" className="fill-muted-foreground">
        {xLabel}
      </text>
      <text
        transform={`translate(11 ${M.t + ih / 2}) rotate(-90)`}
        textAnchor="middle"
        className="fill-muted-foreground"
      >
        {yLabel}
      </text>
    </g>
  )
}

/** Accuracy against stated confidence, binned; the diagonal is perfect calibration. */
export function ReliabilityChart({
  before,
  after,
  label,
}: {
  before: readonly JpReliabilityBin[]
  after: readonly JpReliabilityBin[]
  label: string
}) {
  const x = (v: number) => M.l + v * iw
  const y = (v: number) => M.t + (1 - v) * ih
  const all = [...before, ...after]
  const maxN = Math.max(1, ...all.map((b) => b.n))
  const r = (n: number) => 2.5 + 5 * Math.sqrt(n / maxN)
  const line = (bins: readonly JpReliabilityBin[]) =>
    bins.map((b) => `${x(b.mean_confidence)},${y(b.accuracy)}`).join(" ")
  const ticks = [0, 0.25, 0.5, 0.75, 1]
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      className="h-auto w-full max-w-md"
      role="img"
      aria-label={`Reliability diagram for ${label}: accuracy against stated confidence, before and after calibration`}
    >
      <Axes
        x={x}
        y={y}
        xTicks={ticks}
        yTicks={ticks}
        xLabel="stated confidence"
        yLabel="share matching the experts"
        fx={(v) => fmtPct(v)}
        fy={(v) => fmtPct(v)}
      />
      <line
        x1={x(0)}
        y1={y(0)}
        x2={x(1)}
        y2={y(1)}
        className="stroke-foreground/40"
        strokeDasharray="4 3"
      />
      <polyline
        points={line(before)}
        fill="none"
        className="stroke-muted-foreground"
        strokeWidth={1.5}
      />
      <polyline points={line(after)} fill="none" className="stroke-viz-1" strokeWidth={2} />
      {before.map((b, i) => (
        <circle
          key={`b${i}`}
          cx={x(b.mean_confidence)}
          cy={y(b.accuracy)}
          r={r(b.n)}
          className="fill-background stroke-muted-foreground"
          strokeWidth={2}
        >
          <title>
            {`Stated ${fmtPct(b.mean_confidence)} · matched ${fmtPct(b.accuracy)} · ${b.n} labels (before)`}
          </title>
        </circle>
      ))}
      {after.map((b, i) => (
        <circle
          key={`a${i}`}
          cx={x(b.mean_confidence)}
          cy={y(b.accuracy)}
          r={r(b.n)}
          className="fill-viz-1 stroke-background"
          strokeWidth={2}
        >
          <title>
            {`Calibrated ${fmtPct(b.mean_confidence)} · matched ${fmtPct(b.accuracy)} · ${b.n} labels (after)`}
          </title>
        </circle>
      ))}
    </svg>
  )
}

/** Isotonic map from a judge's (length-adjusted) score to the experts' expected score. */
export function ScoreMapChart({
  x: xs,
  y: ys,
  pooled,
  label,
}: {
  x: readonly number[]
  y: readonly number[]
  pooled?: { x: readonly number[]; y: readonly number[] } | null
  label: string
}) {
  const allX = [...xs, ...(pooled?.x ?? [])]
  const lo = Math.min(0, ...allX)
  const hi = Math.max(2, ...allX)
  const x = (v: number) => M.l + ((v - lo) / (hi - lo)) * iw
  const y = (v: number) => M.t + (1 - v / 2) * ih
  const pts = (px: readonly number[], py: readonly number[]) =>
    px.map((v, i) => `${x(v)},${y(py[i])}`).join(" ")
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      className="h-auto w-full max-w-md"
      role="img"
      aria-label={`Score map for ${label}: judge score against the experts' expected score`}
    >
      <Axes
        x={x}
        y={y}
        xTicks={niceTicks(lo, hi, 4)}
        yTicks={[0, 0.5, 1, 1.5, 2]}
        xLabel="judge score (length-adjusted)"
        yLabel="experts' expected score"
        fx={(v) => v.toFixed(1)}
        fy={(v) => v.toFixed(1)}
      />
      <line
        x1={x(Math.max(lo, 0))}
        y1={y(Math.max(lo, 0))}
        x2={x(Math.min(hi, 2))}
        y2={y(Math.min(hi, 2))}
        className="stroke-foreground/40"
        strokeDasharray="4 3"
      />
      {pooled && (
        <polyline
          points={pts(pooled.x, pooled.y)}
          fill="none"
          className="stroke-muted-foreground"
          strokeWidth={1.5}
          strokeDasharray="5 3"
        />
      )}
      <polyline points={pts(xs, ys)} fill="none" className="stroke-viz-1" strokeWidth={2} />
      {xs.map((v, i) => (
        <circle
          key={i}
          cx={x(v)}
          cy={y(ys[i])}
          r={3.5}
          className="fill-viz-1 stroke-background"
          strokeWidth={1.5}
        >
          <title>{`judge ${v.toFixed(2)} → experts ${ys[i].toFixed(2)}`}</title>
        </circle>
      ))}
    </svg>
  )
}

export function CalibrationTab({ run }: { run: JpRun }) {
  const [judgeId, setJudgeId] = useState(run.judges[0]?.judge.id ?? "")
  const [criterion, setCriterion] = useState(run.criteria[0] ?? "")
  const [table, setTable] = useState(false)
  const j = run.judges.find((r) => r.judge.id === judgeId) ?? run.judges[0]
  if (!j) return null
  const map = j.model.criterion_maps?.[criterion] ?? j.model.score_map
  const pooled = j.model.score_map

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Confidence calibration</CardTitle>
          <CardDescription className="max-w-3xl">
            Each judge states how likely the experts are to give the same score. On the calibration
            split an isotonic map and a Platt map are fitted from stated confidence to how often the
            judge actually matched the expert consensus; the one with the lower log loss is kept.
            Expected calibration error (ECE) is measured on the test split.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="w-0 min-w-full overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Judge</TableHead>
                  <TableHead className="text-right">ECE stated</TableHead>
                  <TableHead className="text-right">ECE calibrated</TableHead>
                  <TableHead>Map kept</TableHead>
                  <TableHead className="text-right">Log loss isotonic / Platt</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {run.judges.map((r) => (
                  <TableRow key={r.judge.id}>
                    <TableCell>{r.judge.label}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {fmtK(r.confidence.ece_before)}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {fmtK(r.confidence.ece_after)}
                    </TableCell>
                    <TableCell>{r.confidence.method}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {fmtK(r.model.confidence_map?.fit_log_loss?.isotonic)} /{" "}
                      {fmtK(r.model.confidence_map?.fit_log_loss?.platt)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <div className="flex flex-wrap items-end justify-between gap-3">
            <Field
              label="Judge"
              value={j.judge.id}
              onChange={setJudgeId}
              width="w-56"
              options={run.judges.map((r) => ({ value: r.judge.id, label: r.judge.label }))}
            />
            <Button
              variant="outline"
              size="sm"
              aria-pressed={table}
              onClick={() => setTable((t) => !t)}
            >
              {table ? "Show charts" : "Show tables"}
            </Button>
          </div>
          <div className="grid gap-6 lg:grid-cols-2">
            <div className="space-y-2">
              <h3 className="text-sm font-medium">Reliability, test split</h3>
              <div className="flex flex-wrap gap-4 text-xs text-muted-foreground">
                <span className="flex items-center gap-1.5">
                  <span className="size-2.5 rounded-full border-2 border-muted-foreground bg-background" />
                  stated (ECE {fmtK(j.confidence.ece_before)})
                </span>
                <span className="flex items-center gap-1.5">
                  <span className="size-2.5 rounded-full bg-viz-1" />
                  calibrated (ECE {fmtK(j.confidence.ece_after)})
                </span>
                <span className="flex items-center gap-1.5">
                  <span className="w-4 border-t border-dashed border-foreground/60" />
                  perfect
                </span>
              </div>
              {table ? (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Bin</TableHead>
                      <TableHead className="text-right">n</TableHead>
                      <TableHead className="text-right">Mean confidence</TableHead>
                      <TableHead className="text-right">Matched</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {(
                      [
                        ["stated", j.confidence.bins_before],
                        ["calibrated", j.confidence.bins_after],
                      ] as const
                    ).flatMap(([kind, bins]) =>
                      bins.map((b) => (
                        <TableRow key={`${kind}${b.lower}`}>
                          <TableCell className="text-xs">
                            {kind} {fmtPct(b.lower)}–{fmtPct(b.upper)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">{b.n}</TableCell>
                          <TableCell className="text-right tabular-nums">
                            {fmtPct(b.mean_confidence, 1)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {fmtPct(b.accuracy, 1)}
                          </TableCell>
                        </TableRow>
                      )),
                    )}
                  </TableBody>
                </Table>
              ) : (
                <ReliabilityChart
                  before={j.confidence.bins_before}
                  after={j.confidence.bins_after}
                  label={j.judge.label}
                />
              )}
            </div>
            <div className="space-y-2">
              <div className="flex flex-wrap items-end justify-between gap-2">
                <h3 className="text-sm font-medium">Score map, calibration split</h3>
                <Field
                  label="Criterion"
                  value={criterion}
                  onChange={setCriterion}
                  width="w-40"
                  options={run.criteria.map((c) => ({ value: c, label: c }))}
                />
              </div>
              <div className="flex flex-wrap gap-4 text-xs text-muted-foreground">
                <span className="flex items-center gap-1.5">
                  <span className="w-4 border-t-2 border-viz-1" />
                  {j.model.criterion_maps?.[criterion]
                    ? `${criterion} map`
                    : "pooled map (fallback)"}
                </span>
                <span className="flex items-center gap-1.5">
                  <span className="w-4 border-t border-dashed border-muted-foreground" />
                  pooled over criteria
                </span>
                <span>
                  length correction {fmtSigned(j.model.verbosity_slope, 2)} per ln(words) · leniency{" "}
                  {fmtSigned(j.leniency, 2)}
                </span>
              </div>
              {!map ? (
                <p className="text-sm text-muted-foreground">
                  Too few calibration labels for a score map: raw scores are used.
                </p>
              ) : table ? (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="text-right">Judge score</TableHead>
                      <TableHead className="text-right">Experts&apos; expected score</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {map.x.map((v, i) => (
                      <TableRow key={i}>
                        <TableCell className="text-right tabular-nums">{v.toFixed(3)}</TableCell>
                        <TableCell className="text-right tabular-nums">
                          {map.y[i].toFixed(3)}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              ) : (
                <ScoreMapChart
                  x={map.x}
                  y={map.y}
                  pooled={j.model.criterion_maps?.[criterion] ? pooled : null}
                  label={`${j.judge.label}, ${criterion}`}
                />
              )}
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
