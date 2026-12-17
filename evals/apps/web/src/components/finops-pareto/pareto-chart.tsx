"use client"

/**
 * Accuracy against mean cost per task, one point per config.
 *
 * One series, one hue (viz-1): identity comes from direct labels, frontier
 * membership from fill (filled = non-dominated, hollow = dominated), the
 * selected config from a ring, and uncertainty from error bars on both axes
 * plus the bootstrap band of best-accuracy-within-budget. Every point has a
 * tooltip; the table view carries the same numbers.
 */
import { Table2 } from "lucide-react"
import { useLayoutEffect, useRef, useState } from "react"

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
import type { FpBandPoint, FpConfigResult, FpSelection } from "@/lib/api/client"
import { formatPercent } from "@/lib/format"
import { cn } from "@/lib/utils"

import { fmtAcc, fmtCost, fmtCostCI, fmtMs } from "./primitives"

const HEIGHT = 288 // px, the plot area

function useWidth<T extends HTMLElement>(fallback: number) {
  const ref = useRef<T>(null)
  const [w, setW] = useState(fallback)
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const update = () => setW(el.getBoundingClientRect().width || fallback)
    update()
    if (typeof ResizeObserver === "undefined") return
    const ro = new ResizeObserver(update)
    ro.observe(el)
    return () => ro.disconnect()
  }, [fallback])
  return [ref, w] as const
}

export interface ChartDomain {
  xMin: number
  xMax: number
  yMin: number
  x: (v: number) => number
  y: (v: number) => number
  xTicks: number[]
  yTicks: number[]
}

/** Log-x / linear-y domain covering every config's intervals and the target. */
export function chartDomain(configs: readonly FpConfigResult[], target: number): ChartDomain {
  const graded = configs.filter((c) => c.estimates.n_graded > 0)
  const lows = graded.map((c) => c.estimates.cost_per_task.lower).filter((v) => v > 0)
  const highs = graded.map((c) => c.estimates.cost_per_task.upper).filter((v) => v > 0)
  const xMin = (lows.length ? Math.min(...lows) : 1e-4) / 1.6
  const xMax = (highs.length ? Math.max(...highs) : 1e-2) * 1.6
  const accLow = Math.min(target, ...graded.map((c) => c.estimates.accuracy.lower))
  const yMin = Math.max(0, Math.floor((accLow - 0.03) * 20) / 20)
  const l0 = Math.log10(xMin)
  const span = Math.log10(xMax) - l0 || 1
  const x = (v: number) => ((Math.log10(Math.max(v, xMin)) - l0) / span) * 100
  const y = (v: number) => (1 - (Math.min(1, Math.max(yMin, v)) - yMin) / (1 - yMin || 1)) * 100
  const xTicks: number[] = []
  for (let d = Math.floor(l0); d <= Math.ceil(Math.log10(xMax)); d++) {
    for (const m of [1, 2, 5]) {
      const v = m * 10 ** d
      if (v >= xMin && v <= xMax) xTicks.push(v)
    }
  }
  const step = 1 - yMin > 0.3 ? 0.1 : 0.05
  const yTicks: number[] = []
  for (let t = Math.ceil(yMin / step - 1e-9) * step; t <= 1 + 1e-9; t += step) {
    yTicks.push(Math.round(t * 100) / 100)
  }
  return { xMin, xMax, yMin, x, y, xTicks, yTicks }
}

/** Step path (post) through the frontier, in 0–100 plot units. */
export function frontierPath(points: readonly { x: number; y: number }[]): string {
  if (!points.length) return ""
  let d = `M ${points[0].x} ${points[0].y}`
  for (let i = 1; i < points.length; i++) {
    d += ` H ${points[i].x} V ${points[i].y}`
  }
  return d
}

function bandPolygon(band: readonly FpBandPoint[], dom: ChartDomain): string {
  const pts = band.filter((b) => b.budget_usd >= dom.xMin && b.budget_usd <= dom.xMax)
  if (pts.length < 2) return ""
  const upper: string[] = []
  const lower: string[] = []
  pts.forEach((b, i) => {
    const x0 = dom.x(b.budget_usd)
    const x1 = i + 1 < pts.length ? dom.x(pts[i + 1].budget_usd) : x0
    upper.push(`${x0},${dom.y(b.upper)}`, `${x1},${dom.y(b.upper)}`)
    lower.push(`${x0},${dom.y(b.lower)}`, `${x1},${dom.y(b.lower)}`)
  })
  return [...upper, ...lower.reverse()].join(" ")
}

interface LabelBox {
  id: string
  text: string
  left: number
  top: number
  width: number
  alignRight: boolean
}

const LABEL_H = 16

/** Greedy placement: preferred side first, then the alternatives, avoiding earlier labels. */
export function placeLabels(
  marks: readonly { id: string; text: string; px: number; py: number; onFrontier: boolean }[],
  width: number,
): LabelBox[] {
  const placed: LabelBox[] = []
  const overlaps = (a: LabelBox) =>
    placed.some(
      (b) =>
        a.left < b.left + b.width &&
        b.left < a.left + a.width &&
        a.top < b.top + LABEL_H &&
        b.top < a.top + LABEL_H,
    )
  for (const m of [...marks].sort((a, b) => a.px - b.px)) {
    const w = m.text.length * 6.6 + 6
    const right = m.px + w + 12 > width
    const left = right ? m.px - 10 - w : m.px + 10
    const tops = m.onFrontier
      ? [m.py - 22, m.py + 8, m.py - 40, m.py + 26]
      : [m.py + 8, m.py - 22, m.py + 26, m.py - 40]
    let box: LabelBox = { id: m.id, text: m.text, left, top: tops[0], width: w, alignRight: right }
    for (const t of tops) {
      const candidate = { ...box, top: t }
      if (!overlaps(candidate)) {
        box = candidate
        break
      }
    }
    placed.push(box)
  }
  return placed
}

function status(c: FpConfigResult, sel: FpSelection): string {
  const id = c.config.id
  const parts: string[] = []
  if (sel.chosen === id) parts.push("selected")
  if (sel.naive_choice === id && sel.naive_is_unsafe) parts.push("naive pick (unsafe)")
  parts.push(c.on_frontier ? "on the frontier" : `dominated by ${c.dominated_by.join(", ")}`)
  return parts.join(" · ")
}

export function ParetoChart({
  configs,
  band,
  selection,
  confidence,
}: {
  configs: readonly FpConfigResult[]
  band: readonly FpBandPoint[]
  selection: FpSelection
  confidence: number
}) {
  const [table, setTable] = useState(false)
  const [ref, width] = useWidth<HTMLDivElement>(720)
  const graded = configs.filter((c) => c.estimates.n_graded > 0)
  const dom = chartDomain(graded, selection.target)
  const front = graded
    .filter((c) => c.on_frontier)
    .sort((a, b) => a.estimates.cost_per_task.value - b.estimates.cost_per_task.value)
    .map((c) => ({
      x: dom.x(c.estimates.cost_per_task.value),
      y: dom.y(c.estimates.accuracy.value),
    }))
  const labels = placeLabels(
    graded.map((c) => ({
      id: c.config.id,
      text: c.config.id + (selection.chosen === c.config.id ? " (selected)" : ""),
      px: (dom.x(c.estimates.cost_per_task.value) / 100) * width,
      py: (dom.y(c.estimates.accuracy.value) / 100) * HEIGHT,
      onFrontier: c.on_frontier,
    })),
    width,
  )
  const conf = formatPercent(confidence)
  const summary =
    `Accuracy against mean cost per task for ${graded.length} configs. ` +
    `Frontier, cheapest first: ${
      front.length
        ? graded
            .filter((c) => c.on_frontier)
            .map((c) => c.config.id)
            .join(", ")
        : "none"
    }. ` +
    `Selected at a ${formatPercent(selection.target)} target: ${selection.chosen ?? "none"}.`

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <ul
          className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground"
          aria-label="Legend"
        >
          <li className="inline-flex items-center gap-1.5">
            <span className="size-2.5 rounded-full bg-viz-1" aria-hidden /> on the frontier
          </li>
          <li className="inline-flex items-center gap-1.5">
            <span
              className="size-2.5 rounded-full border-2 border-viz-1 bg-background"
              aria-hidden
            />
            dominated
          </li>
          <li className="inline-flex items-center gap-1.5">
            <span
              className="size-2.5 rounded-full bg-viz-1 ring-2 ring-foreground ring-offset-1 ring-offset-background"
              aria-hidden
            />
            selected
          </li>
          <li className="inline-flex items-center gap-1.5">
            <span className="h-0.5 w-4 bg-viz-1" aria-hidden /> Pareto frontier
          </li>
          <li className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-4 rounded-sm bg-viz-1/15" aria-hidden /> best accuracy within
            budget ({conf} band)
          </li>
          <li className="inline-flex items-center gap-1.5">
            <span className="w-4 border-t border-dashed border-muted-foreground" aria-hidden />
            target
          </li>
        </ul>
        <Button
          variant="outline"
          size="sm"
          onClick={() => setTable((t) => !t)}
          aria-pressed={table}
        >
          <Table2 />
          {table ? "Chart" : "Table"}
          <span className="sr-only"> view of the Pareto frontier</span>
        </Button>
      </div>

      {table ? (
        <FrontierTable configs={configs} selection={selection} conf={conf} />
      ) : (
        <div className="grid grid-cols-[2.75rem_1fr] gap-x-2">
          <div
            className="relative text-[11px] text-muted-foreground tabular-nums"
            style={{ height: HEIGHT }}
            aria-hidden
          >
            {dom.yTicks.map((t) => (
              <span
                key={t}
                className="absolute right-0 -translate-y-1/2"
                style={{ top: `${dom.y(t)}%` }}
              >
                {formatPercent(t)}
              </span>
            ))}
          </div>
          <div
            ref={ref}
            className="relative"
            style={{ height: HEIGHT }}
            role="img"
            aria-label={summary}
          >
            <svg
              className="absolute inset-0 size-full overflow-visible"
              viewBox="0 0 100 100"
              preserveAspectRatio="none"
              aria-hidden
            >
              {dom.yTicks.map((t) => (
                <line
                  key={`y${t}`}
                  x1="0"
                  x2="100"
                  y1={dom.y(t)}
                  y2={dom.y(t)}
                  stroke="var(--viz-grid)"
                  vectorEffect="non-scaling-stroke"
                />
              ))}
              {dom.xTicks.map((t) => (
                <line
                  key={`x${t}`}
                  y1="0"
                  y2="100"
                  x1={dom.x(t)}
                  x2={dom.x(t)}
                  stroke="var(--viz-grid)"
                  vectorEffect="non-scaling-stroke"
                />
              ))}
              <line
                x1="0"
                x2="100"
                y1="100"
                y2="100"
                stroke="var(--viz-axis)"
                vectorEffect="non-scaling-stroke"
              />
              <polygon points={bandPolygon(band, dom)} fill="var(--viz-1)" fillOpacity="0.12" />
              <line
                x1="0"
                x2="100"
                y1={dom.y(selection.target)}
                y2={dom.y(selection.target)}
                stroke="var(--muted-foreground)"
                strokeDasharray="5 4"
                vectorEffect="non-scaling-stroke"
              />
              <path
                d={frontierPath(front)}
                fill="none"
                stroke="var(--viz-1)"
                strokeWidth="2"
                vectorEffect="non-scaling-stroke"
              />
              {graded.map((c) => {
                const e = c.estimates
                const cx = dom.x(e.cost_per_task.value)
                const cy = dom.y(e.accuracy.value)
                return (
                  <g key={c.config.id} stroke="var(--viz-1)" strokeWidth="1">
                    <line
                      x1={dom.x(e.cost_per_task.lower)}
                      x2={dom.x(e.cost_per_task.upper)}
                      y1={cy}
                      y2={cy}
                      vectorEffect="non-scaling-stroke"
                    />
                    <line
                      x1={cx}
                      x2={cx}
                      y1={dom.y(e.accuracy.lower)}
                      y2={dom.y(e.accuracy.upper)}
                      vectorEffect="non-scaling-stroke"
                    />
                  </g>
                )
              })}
            </svg>
            <span
              className="absolute left-1 text-[11px] text-muted-foreground"
              style={{ top: `calc(${dom.y(selection.target)}% + 3px)` }}
              aria-hidden
            >
              target {formatPercent(selection.target)}: the {conf} lower bound must clear it
            </span>
            {graded.map((c) => {
              const e = c.estimates
              const id = c.config.id
              const chosen = selection.chosen === id
              return (
                <Tooltip key={id}>
                  <TooltipTrigger asChild>
                    <button
                      type="button"
                      aria-label={`${id}: accuracy ${fmtAcc(e.accuracy)}, ${fmtCost(e.cost_per_task.value)} per task, ${status(c, selection)}`}
                      className="absolute flex size-6 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      style={{
                        left: `${dom.x(e.cost_per_task.value)}%`,
                        top: `${dom.y(e.accuracy.value)}%`,
                      }}
                    >
                      <span
                        className={cn(
                          "size-3 rounded-full border-2 border-viz-1",
                          c.on_frontier ? "bg-viz-1" : "bg-background",
                          chosen && "ring-2 ring-foreground ring-offset-2 ring-offset-background",
                        )}
                      />
                    </button>
                  </TooltipTrigger>
                  <TooltipContent className="max-w-xs text-xs">
                    <div className="space-y-0.5">
                      <div className="font-medium">{c.config.label}</div>
                      <div className="text-muted-foreground">{c.spec}</div>
                      <div className="mt-1 tabular-nums">Accuracy {fmtAcc(e.accuracy)}</div>
                      <div className="tabular-nums">
                        Cost per task {fmtCost(e.cost_per_task.value)} ({conf}:{" "}
                        {fmtCostCI(e.cost_per_task)})
                      </div>
                      <div className="tabular-nums">
                        Cost per correct task {fmtCost(e.cost_per_correct_task?.value)}
                      </div>
                      <div className="tabular-nums">
                        Latency p50 {fmtMs(e.latency_p50_ms?.value)} · p95{" "}
                        {fmtMs(e.latency_p95_ms?.value)}
                      </div>
                      <div className="tabular-nums">
                        On the frontier in {formatPercent(e.frontier_probability)} of bootstrap
                        resamples
                      </div>
                      <div className="mt-1">{status(c, selection)}</div>
                    </div>
                  </TooltipContent>
                </Tooltip>
              )
            })}
            {labels.map((l) => (
              <span
                key={l.id}
                className={cn(
                  "pointer-events-none absolute text-xs whitespace-nowrap",
                  selection.chosen === l.id
                    ? "font-semibold text-foreground"
                    : "text-foreground/80",
                )}
                style={{
                  left: l.left,
                  top: l.top,
                  width: l.width,
                  textAlign: l.alignRight ? "right" : "left",
                }}
                aria-hidden
              >
                {l.text}
              </span>
            ))}
          </div>
          <div />
          <div className="relative h-5 text-[11px] text-muted-foreground tabular-nums" aria-hidden>
            {dom.xTicks.map((t) => (
              <span
                key={t}
                className="absolute top-1 -translate-x-1/2"
                style={{ left: `${dom.x(t)}%` }}
              >
                {fmtCost(t)}
              </span>
            ))}
          </div>
          <div />
          <div className="flex justify-between text-xs text-muted-foreground">
            <span>Accuracy ↑</span>
            <span>Mean cost per task (log scale) →</span>
          </div>
        </div>
      )}
    </div>
  )
}

function FrontierTable({
  configs,
  selection,
  conf,
}: {
  configs: readonly FpConfigResult[]
  selection: FpSelection
  conf: string
}) {
  const rows = [...configs].sort(
    (a, b) => a.estimates.cost_per_task.value - b.estimates.cost_per_task.value,
  )
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Config</TableHead>
          <TableHead className="text-right">Accuracy [{conf} CI]</TableHead>
          <TableHead className="text-right">Cost per task</TableHead>
          <TableHead className="text-right">{conf} CI</TableHead>
          <TableHead className="text-right">P(frontier)</TableHead>
          <TableHead>Status</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((c) => (
          <TableRow key={c.config.id}>
            <TableCell className="font-medium">{c.config.id}</TableCell>
            <TableCell className="text-right tabular-nums">
              {fmtAcc(c.estimates.accuracy)}
            </TableCell>
            <TableCell className="text-right tabular-nums">
              {fmtCost(c.estimates.cost_per_task.value)}
            </TableCell>
            <TableCell className="text-right tabular-nums">
              {fmtCostCI(c.estimates.cost_per_task)}
            </TableCell>
            <TableCell className="text-right tabular-nums">
              {formatPercent(c.estimates.frontier_probability)}
            </TableCell>
            <TableCell className="text-xs">{status(c, selection)}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}
