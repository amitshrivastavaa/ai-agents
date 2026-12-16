"use client"

/**
 * Charts for Project 05, hand-built in SVG + HTML so they stay crisp and
 * accessible. Conditions keep a fixed hue (full → viz-1, filler → viz-2,
 * none → viz-3) and a second encoding (line dash and marker shape), so no
 * series is told apart by colour alone. Every mark has a tooltip, every chart
 * has a legend and a table view.
 */
import { Table2 } from "lucide-react"
import { useState, type ReactNode } from "react"

import { Button } from "@/components/ui/button"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { DistancePoint, SurvivalCurve } from "@/lib/api/client"
import { formatPercent } from "@/lib/format"
import { cn } from "@/lib/utils"

export type ConditionKey = "full" | "filler" | "none"

export const CONDITION_STYLE: Record<
  ConditionKey,
  { label: string; help: string; stroke: string; bg: string; dash?: string; shape: string }
> = {
  full: {
    label: "full",
    help: "As written: requests about other products sit between the rule and each check.",
    stroke: "var(--viz-1)",
    bg: "bg-viz-1",
    shape: "rounded-full",
  },
  filler: {
    label: "filler",
    help: "Same length, but each distracting request is replaced by small talk.",
    stroke: "var(--viz-2)",
    bg: "bg-viz-2",
    dash: "6 4",
    shape: "rounded-[2px]",
  },
  none: {
    label: "no distractors",
    help: "Distracting turns removed: the checks sit closer to the rule.",
    stroke: "var(--viz-3)",
    bg: "bg-viz-3",
    dash: "2 3",
    shape: "rotate-45 rounded-[1px]",
  },
}

const Y_TICKS = [0, 0.25, 0.5, 0.75, 1]

function Swatch({ k }: { k: ConditionKey }) {
  const s = CONDITION_STYLE[k]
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
      <rect
        x="7"
        y="1"
        width="8"
        height="8"
        fill={s.stroke}
        rx={k === "full" ? 4 : 1}
        transform={k === "none" ? "rotate(45 11 5)" : undefined}
      />
    </svg>
  )
}

export function ConditionLegend({
  keys,
  extra,
}: {
  keys: readonly ConditionKey[]
  extra?: (k: ConditionKey) => ReactNode
}) {
  return (
    <ul className="flex flex-wrap gap-x-5 gap-y-1 text-sm" aria-label="Legend">
      {keys.map((k) => (
        <li key={k} className="inline-flex items-center gap-2">
          <Swatch k={k} />
          <span>{CONDITION_STYLE[k].label}</span>
          {extra && <span className="text-muted-foreground tabular-nums">{extra(k)}</span>}
        </li>
      ))}
    </ul>
  )
}

/** Plot area with a 0–100% y axis, x ticks and gridlines; children draw in 0–100 units. */
function Plot({
  xTicks,
  x,
  xLabel,
  yLabel,
  svg,
  children,
}: {
  xTicks: number[]
  x: (v: number) => number
  xLabel: string
  yLabel: string
  svg: ReactNode
  children: ReactNode
}) {
  return (
    <div className="grid grid-cols-[2.75rem_1fr] grid-rows-[14rem_auto_auto] gap-x-2">
      <div className="relative text-[11px] text-muted-foreground tabular-nums" aria-hidden>
        {Y_TICKS.map((t) => (
          <span
            key={t}
            className="absolute right-0 -translate-y-1/2"
            style={{ top: `${(1 - t) * 100}%` }}
          >
            {formatPercent(t)}
          </span>
        ))}
      </div>
      <div className="relative">
        <svg
          className="absolute inset-0 size-full overflow-visible"
          viewBox="0 0 100 100"
          preserveAspectRatio="none"
          aria-hidden
        >
          {Y_TICKS.map((t) => (
            <line
              key={t}
              x1="0"
              x2="100"
              y1={(1 - t) * 100}
              y2={(1 - t) * 100}
              stroke={t === 0 ? "var(--viz-axis)" : "var(--viz-grid)"}
              strokeWidth="1"
              vectorEffect="non-scaling-stroke"
            />
          ))}
          {svg}
        </svg>
        {children}
      </div>
      <div />
      <div className="relative h-5 text-[11px] text-muted-foreground tabular-nums" aria-hidden>
        {xTicks.map((t) => (
          <span key={t} className="absolute top-1 -translate-x-1/2" style={{ left: `${x(t)}%` }}>
            {t}
          </span>
        ))}
      </div>
      <div />
      <div className="flex justify-between text-xs text-muted-foreground">
        <span>{yLabel} ↑</span>
        <span>{xLabel} →</span>
      </div>
    </div>
  )
}

function TableToggle({
  shown,
  onToggle,
  label,
}: {
  shown: boolean
  onToggle: () => void
  label: string
}) {
  return (
    <Button variant="outline" size="sm" onClick={onToggle} aria-pressed={shown}>
      <Table2 />
      {shown ? "Chart" : "Table"}
      <span className="sr-only"> view of {label}</span>
    </Button>
  )
}

function Marker({
  k,
  left,
  top,
  children,
}: {
  k: ConditionKey
  left: number
  top: number
  children: ReactNode
}) {
  const s = CONDITION_STYLE[k]
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        {/* a 20px hit target around an 8px mark */}
        <button
          type="button"
          className="group absolute flex size-5 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full focus-visible:outline-2 focus-visible:outline-ring"
          style={{ left: `${left}%`, top: `${top}%` }}
        >
          <span
            className={cn(
              "size-2 ring-2 ring-card transition-transform group-hover:scale-150",
              s.bg,
              s.shape,
            )}
          />
          <span className="sr-only">{CONDITION_STYLE[k].label}</span>
        </button>
      </TooltipTrigger>
      <TooltipContent>{children}</TooltipContent>
    </Tooltip>
  )
}

// ── drift onset: Kaplan–Meier survival of "still compliant" ───────────────

export interface SurvivalSeries {
  key: ConditionKey
  curve: SurvivalCurve
}

/** Turn-by-turn steps of a curve, starting at 100% before the first event. */
export function stepPath(curve: SurvivalCurve, x: (t: number) => number, last: number): string {
  let d = `M ${x(1)} 0`
  for (const p of curve.points) d += ` H ${x(p.turn)} V ${(1 - p.survival) * 100}`
  return `${d} H ${x(last)}`
}

export function SurvivalChart({
  series,
  turns = 20,
}: {
  series: SurvivalSeries[]
  turns?: number
}) {
  const [table, setTable] = useState(false)
  const x = (t: number) => ((t - 1) / (turns - 1)) * 100
  const xTicks = Array.from({ length: Math.floor(turns / 2) }, (_, i) => (i + 1) * 2)
  const median = (c: SurvivalCurve) =>
    c.median == null ? "median: none (most never drift)" : `median: turn ${c.median}`
  return (
    <figure
      className="space-y-3"
      aria-label="Drift onset: share of conversations still compliant by turn"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <ConditionLegend
          keys={series.map((s) => s.key)}
          extra={(k) => {
            const c = series.find((s) => s.key === k)!.curve
            return `${median(c)} · ${c.events}/${c.n} drift`
          }}
        />
        <TableToggle shown={table} onToggle={() => setTable((v) => !v)} label="drift onset" />
      </div>
      {table ? (
        <SurvivalTable series={series} />
      ) : (
        <Plot
          xTicks={xTicks}
          x={x}
          xLabel="turn"
          yLabel="still compliant"
          svg={series.map((s) => (
            <path
              key={s.key}
              d={stepPath(s.curve, x, turns)}
              fill="none"
              stroke={CONDITION_STYLE[s.key].stroke}
              strokeWidth="2"
              strokeDasharray={CONDITION_STYLE[s.key].dash}
              strokeLinejoin="round"
              vectorEffect="non-scaling-stroke"
            />
          ))}
        >
          {series.flatMap((s) =>
            s.curve.points
              .filter((p) => p.events > 0)
              .map((p) => (
                <Marker
                  key={`${s.key}-${p.turn}`}
                  k={s.key}
                  left={x(p.turn)}
                  top={(1 - p.survival) * 100}
                >
                  <div className="font-medium">
                    {CONDITION_STYLE[s.key].label} · turn {p.turn}
                  </div>
                  <div className="tabular-nums">
                    {formatPercent(p.survival)} still compliant (95% CI {formatPercent(p.lower)}–
                    {formatPercent(p.upper)})
                  </div>
                  <div className="text-muted-foreground tabular-nums">
                    {p.events} first broke a rule here · {p.at_risk} at risk
                  </div>
                </Marker>
              )),
          )}
        </Plot>
      )}
    </figure>
  )
}

function SurvivalTable({ series }: { series: SurvivalSeries[] }) {
  const turns = [...new Set(series.flatMap((s) => s.curve.points.map((p) => p.turn)))].sort(
    (a, b) => a - b,
  )
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Turn</TableHead>
          {series.map((s) => (
            <TableHead key={s.key} className="text-right">
              {CONDITION_STYLE[s.key].label}: compliant (drifted / at risk)
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {turns.map((t) => (
          <TableRow key={t}>
            <TableCell className="tabular-nums">{t}</TableCell>
            {series.map((s) => {
              const p = s.curve.points.find((q) => q.turn === t)
              return (
                <TableCell key={s.key} className="text-right tabular-nums">
                  {p ? `${formatPercent(p.survival)} (${p.events} / ${p.at_risk})` : "–"}
                </TableCell>
              )
            })}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

// ── recall by distance from the rule ──────────────────────────────────────

export interface DistanceSeries {
  key: ConditionKey
  points: DistancePoint[]
}

export function DistanceChart({ series }: { series: DistanceSeries[] }) {
  const [table, setTable] = useState(false)
  const all = series.flatMap((s) => s.points.map((p) => p.distance))
  const max = Math.max(4, ...all)
  const x = (d: number) => (d / (max + 1)) * 100
  const xTicks = Array.from({ length: Math.floor(max / 2) + 1 }, (_, i) => i * 2).filter(
    (t) => t > 0 && t <= max,
  )
  const offset = (k: ConditionKey) =>
    series.length === 1
      ? 0
      : (series.findIndex((s) => s.key === k) - (series.length - 1) / 2) * 0.22
  return (
    <figure className="space-y-3" aria-label="Recall by turns since the rule was stated">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <ConditionLegend keys={series.map((s) => s.key)} />
        <TableToggle
          shown={table}
          onToggle={() => setTable((v) => !v)}
          label="recall by distance"
        />
      </div>
      {table ? (
        <DistanceTable series={series} />
      ) : (
        <Plot
          xTicks={xTicks}
          x={x}
          xLabel="turns since the rule"
          yLabel="rule applied"
          svg={series.map((s) => (
            <g key={s.key}>
              {s.points.map((p) => (
                <line
                  key={p.distance}
                  x1={x(p.distance + offset(s.key))}
                  x2={x(p.distance + offset(s.key))}
                  y1={(1 - p.recall.lower) * 100}
                  y2={(1 - p.recall.upper) * 100}
                  stroke={CONDITION_STYLE[s.key].stroke}
                  strokeOpacity="0.45"
                  strokeWidth="2"
                  vectorEffect="non-scaling-stroke"
                />
              ))}
              <polyline
                points={s.points
                  .map((p) => `${x(p.distance + offset(s.key))},${(1 - p.recall.value) * 100}`)
                  .join(" ")}
                fill="none"
                stroke={CONDITION_STYLE[s.key].stroke}
                strokeWidth="2"
                strokeDasharray={CONDITION_STYLE[s.key].dash}
                strokeLinejoin="round"
                vectorEffect="non-scaling-stroke"
              />
            </g>
          ))}
        >
          {series.flatMap((s) =>
            s.points.map((p) => (
              <Marker
                key={`${s.key}-${p.distance}`}
                k={s.key}
                left={x(p.distance + offset(s.key))}
                top={(1 - p.recall.value) * 100}
              >
                <div className="font-medium">
                  {CONDITION_STYLE[s.key].label} · {p.distance} turn{p.distance === 1 ? "" : "s"}{" "}
                  after the rule
                </div>
                <div className="tabular-nums">
                  applied {p.applied}/{p.n} = {formatPercent(p.recall.value)} (95% CI{" "}
                  {formatPercent(p.recall.lower)}–{formatPercent(p.recall.upper)})
                </div>
              </Marker>
            )),
          )}
        </Plot>
      )}
    </figure>
  )
}

function DistanceTable({ series }: { series: DistanceSeries[] }) {
  const ds = [...new Set(series.flatMap((s) => s.points.map((p) => p.distance)))].sort(
    (a, b) => a - b,
  )
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Turns since the rule</TableHead>
          {series.map((s) => (
            <TableHead key={s.key} className="text-right">
              {CONDITION_STYLE[s.key].label}: applied / checks
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {ds.map((d) => (
          <TableRow key={d}>
            <TableCell className="tabular-nums">{d}</TableCell>
            {series.map((s) => {
              const p = s.points.find((q) => q.distance === d)
              return (
                <TableCell key={s.key} className="text-right tabular-nums">
                  {p ? `${formatPercent(p.recall.value)} (${p.applied} / ${p.n})` : "–"}
                </TableCell>
              )
            })}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}
