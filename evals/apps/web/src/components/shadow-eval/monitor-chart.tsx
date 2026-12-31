"use client"

/**
 * One monitor over the life of an experiment, as two charts on a shared
 * x-axis (pairs observed), never one chart with two y-scales:
 *
 * 1. the running estimate with its confidence sequence (the band), and the
 *    no-regression reference line;
 * 2. the betting test's evidence against "no regression" (log10 e-value),
 *    with the 1/α line it must cross to alert.
 *
 * One series per chart, one hue (viz-1). The alert and the safe call are
 * vertical rules in the status colours, always labelled in words. A shared
 * crosshair shows every number at the hovered pair; the table view carries
 * the same history.
 */
import { Table2 } from "lucide-react"
import { useLayoutEffect, useRef, useState, type PointerEvent } from "react"

import { Button } from "@/components/ui/button"
import { ScrollArea } from "@/components/ui/scroll-area"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { ShHistoryPoint, ShMonitorState } from "@/lib/api/client"

import { fmtE, fmtEstimate, fmtInt } from "./primitives"

const HEIGHT = 168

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

/** Axis labels: as few decimals as the tick spacing needs ("−4 pts", "2.5%"). */
export function fmtTick(cfg: ShMonitorState["config"], v: number, ticks: readonly number[]) {
  const step = ticks.length > 1 ? Math.abs(ticks[1] - ticks[0]) * 100 : 1
  const digits = step >= 1 && Number.isInteger(Math.round(step * 1e6) / 1e6) ? 0 : 1
  if (cfg.shape === "paired_difference") {
    const pts = Math.round(v * 100 * 10 ** digits) / 10 ** digits
    return pts === 0 ? "0" : `${pts > 0 ? "+" : "−"}${Math.abs(pts).toFixed(digits)}`
  }
  return `${(v * 100).toFixed(digits)}%`
}

/** "Nice" ticks covering [lo, hi]. */
export function niceTicks(lo: number, hi: number, count = 4): number[] {
  if (!(hi > lo)) return [lo]
  const raw = (hi - lo) / count
  const mag = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw
  const out: number[] = []
  for (let t = Math.ceil(lo / step) * step; t <= hi + step * 1e-9; t += step) {
    out.push(Math.round(t / step) * step)
  }
  return out
}

/**
 * The estimate chart's y-range. Early confidence sequences are nearly the
 * whole range, so the range follows the band once 20% of the pairs are in
 * (earlier band is clipped), and always includes the reference line.
 */
export function estimateDomain(state: ShMonitorState, reference: number): [number, number] {
  const h = state.history
  const n = h.length ? h[h.length - 1].n : 0
  const settled = h.filter((p) => p.n >= Math.max(20, n * 0.2))
  const pts = settled.length ? settled : h
  let lo = Math.min(reference, ...pts.map((p) => p.lower))
  let hi = Math.max(reference, ...pts.map((p) => p.upper))
  if (!(hi > lo)) {
    lo -= 0.01
    hi += 0.01
  }
  const pad = (hi - lo) * 0.08
  return [lo - pad, hi + pad]
}

export function referenceLine(state: ShMonitorState): number {
  const c = state.config
  return c.shape === "paired_difference" ? -c.margin : 0.5
}

/** Index of the history point nearest to pair ``n``. */
export function nearest(history: readonly ShHistoryPoint[], n: number): number {
  let best = 0
  for (let i = 1; i < history.length; i++) {
    if (Math.abs(history[i].n - n) < Math.abs(history[best].n - n)) best = i
  }
  return best
}

interface Frame {
  x: (n: number) => number
  nMax: number
}

function Panel({
  title,
  label,
  yTicks,
  fmtTick,
  y,
  frame,
  hover,
  children,
  onHover,
  width,
  innerRef,
  overlay,
}: {
  title: string
  label: string
  yTicks: number[]
  fmtTick: (v: number) => string
  y: (v: number) => number
  frame: Frame
  hover: number | null
  children: React.ReactNode
  onHover: (n: number | null) => void
  width: number
  innerRef?: React.Ref<HTMLDivElement>
  /** HTML drawn over the plot (labels that must stay crisp). */
  overlay?: React.ReactNode
}) {
  const move = (e: PointerEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    const f = Math.min(1, Math.max(0, (e.clientX - r.left) / (r.width || width)))
    onHover(f * frame.nMax)
  }
  return (
    <div>
      <div className="mb-1 text-xs font-medium text-muted-foreground">{title}</div>
      <div className="grid grid-cols-[3.25rem_1fr] gap-x-2">
        <div
          className="relative text-[11px] text-muted-foreground tabular-nums"
          style={{ height: HEIGHT }}
          aria-hidden
        >
          {yTicks.map((t) => (
            <span key={t} className="absolute right-0 -translate-y-1/2" style={{ top: `${y(t)}%` }}>
              {fmtTick(t)}
            </span>
          ))}
        </div>
        <div
          ref={innerRef}
          className="relative touch-none"
          style={{ height: HEIGHT }}
          role="img"
          aria-label={label}
          onPointerMove={move}
          onPointerDown={move}
          onPointerLeave={() => onHover(null)}
        >
          <svg
            className="absolute inset-0 size-full overflow-visible"
            viewBox="0 0 100 100"
            preserveAspectRatio="none"
            aria-hidden
          >
            {yTicks.map((t) => (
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
            {children}
            {hover != null && (
              <line
                x1={frame.x(hover)}
                x2={frame.x(hover)}
                y1="0"
                y2="100"
                stroke="var(--viz-axis)"
                vectorEffect="non-scaling-stroke"
              />
            )}
          </svg>
          {overlay}
        </div>
      </div>
    </div>
  )
}

function DecisionRules({ state, frame }: { state: ShMonitorState; frame: Frame }) {
  return (
    <>
      {state.alert_at != null && (
        <line
          x1={frame.x(state.alert_at)}
          x2={frame.x(state.alert_at)}
          y1="0"
          y2="100"
          stroke="var(--status-critical)"
          strokeWidth="2"
          strokeDasharray="4 3"
          vectorEffect="non-scaling-stroke"
        />
      )}
      {state.safe_at != null && (
        <line
          x1={frame.x(state.safe_at)}
          x2={frame.x(state.safe_at)}
          y1="0"
          y2="100"
          stroke="var(--status-good)"
          strokeWidth="2"
          strokeDasharray="4 3"
          vectorEffect="non-scaling-stroke"
        />
      )}
    </>
  )
}

function RuleLabels({ state, frame }: { state: ShMonitorState; frame: Frame }) {
  const items = [
    state.alert_at != null && { n: state.alert_at, text: "alert", tone: "text-status-critical" },
    state.safe_at != null && { n: state.safe_at, text: "safe", tone: "text-status-good" },
  ].filter(Boolean) as { n: number; text: string; tone: string }[]
  return (
    <>
      {items.map((it) => (
        <span
          key={it.text}
          className={`pointer-events-none absolute top-1 rounded bg-background/90 px-1 text-[11px] font-medium whitespace-nowrap ${it.tone} ${frame.x(it.n) > 80 ? "-translate-x-[calc(100%+4px)]" : "translate-x-1"}`}
          style={{ left: `${frame.x(it.n)}%` }}
        >
          {it.text} @ {fmtInt(it.n)}
        </span>
      ))}
    </>
  )
}

export function MonitorChart({ state }: { state: ShMonitorState }) {
  const [table, setTable] = useState(false)
  const [hover, setHover] = useState<number | null>(null)
  const [ref, width] = useWidth<HTMLDivElement>(640)
  const cfg = state.config
  const h = state.history
  if (!h.length) {
    return <p className="text-sm text-muted-foreground">No pairs observed for this metric.</p>
  }
  const nMax = Math.max(h[h.length - 1].n, 1)
  const frame: Frame = { x: (n) => (n / nMax) * 100, nMax }
  const ref0 = referenceLine(state)
  const [lo, hi] = estimateDomain(state, ref0)
  const yEst = (v: number) => (1 - (Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo)) * 100
  const threshold = Math.log10(1 / cfg.alpha)
  const eMin = Math.min(-1, ...h.map((p) => p.log10_e))
  const eMax = Math.max(threshold * 1.25, ...h.map((p) => p.log10_e))
  const yE = (v: number) => (1 - (v - eMin) / (eMax - eMin)) * 100
  const estTicks = niceTicks(lo, hi)
  const eTicks = niceTicks(eMin, eMax)

  const line = h.map((p) => `${frame.x(p.n)},${yEst(p.estimate)}`).join(" ")
  const band = [
    ...h.map((p) => `${frame.x(p.n)},${yEst(p.upper)}`),
    ...[...h].reverse().map((p) => `${frame.x(p.n)},${yEst(p.lower)}`),
  ].join(" ")
  const eLine = h.map((p) => `${frame.x(p.n)},${yE(p.log10_e)}`).join(" ")
  const hp = hover != null ? h[nearest(h, hover)] : null
  const last = h[h.length - 1]
  const what = cfg.shape === "paired_difference" ? "difference" : "share over tolerance"

  const estLabel =
    `${cfg.label}: running ${what} with its ${((1 - 2 * cfg.alpha) * 100).toFixed(0)}% confidence ` +
    `sequence over ${fmtInt(nMax)} pairs; now ${fmtEstimate(cfg, last.estimate)} ` +
    `[${fmtEstimate(cfg, last.lower)}, ${fmtEstimate(cfg, last.upper)}].` +
    (state.alert_at != null ? ` Alert at pair ${fmtInt(state.alert_at)}.` : "") +
    (state.safe_at != null ? ` Safe at pair ${fmtInt(state.safe_at)}.` : "")
  const eLabel =
    `${cfg.label}: evidence of a regression (log10 e-value) over ${fmtInt(nMax)} pairs; ` +
    `alert line at e = ${fmtE(threshold)} (1/α); now ${fmtE(last.log10_e)}.`

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <ul
          className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground"
          aria-label="Legend"
        >
          <li className="inline-flex items-center gap-1.5">
            <span className="h-0.5 w-4 bg-viz-1" aria-hidden /> estimate
          </li>
          <li className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-4 rounded-sm bg-viz-1/20" aria-hidden /> confidence sequence
          </li>
          <li className="inline-flex items-center gap-1.5">
            <span className="w-4 border-t border-dashed border-muted-foreground" aria-hidden />
            {cfg.shape === "paired_difference" ? "no-regression line" : "half of requests"} / 1/α
          </li>
          <li className="inline-flex items-center gap-1.5">
            <span className="h-3 border-l-2 border-dashed border-status-critical" aria-hidden />
            alert
          </li>
          <li className="inline-flex items-center gap-1.5">
            <span className="h-3 border-l-2 border-dashed border-status-good" aria-hidden />
            safe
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
          <span className="sr-only"> view of the {cfg.label} monitor</span>
        </Button>
      </div>

      {table ? (
        <HistoryTable state={state} />
      ) : (
        <div className="relative space-y-4">
          <Panel
            title={`${cfg.label}: ${what} (shadow vs production${cfg.shape === "paired_difference" ? ", in points" : ""})`}
            label={estLabel}
            yTicks={estTicks}
            fmtTick={(v) => fmtTick(cfg, v, estTicks)}
            y={yEst}
            frame={frame}
            hover={hover}
            onHover={setHover}
            width={width}
            innerRef={ref}
            overlay={<RuleLabels state={state} frame={frame} />}
          >
            <polygon points={band} fill="var(--viz-1)" fillOpacity="0.18" />
            <line
              x1="0"
              x2="100"
              y1={yEst(ref0)}
              y2={yEst(ref0)}
              stroke="var(--muted-foreground)"
              strokeDasharray="5 4"
              vectorEffect="non-scaling-stroke"
            />
            <polyline
              points={line}
              fill="none"
              stroke="var(--viz-1)"
              strokeWidth="2"
              vectorEffect="non-scaling-stroke"
            />
            <DecisionRules state={state} frame={frame} />
          </Panel>
          <Panel
            title="Evidence of a regression: e-value (log scale); alerts when it reaches 1/α"
            label={eLabel}
            yTicks={eTicks}
            fmtTick={(v) => (Number.isInteger(v) ? `10^${v}` : "")}
            y={yE}
            frame={frame}
            hover={hover}
            onHover={setHover}
            width={width}
          >
            <line
              x1="0"
              x2="100"
              y1={yE(threshold)}
              y2={yE(threshold)}
              stroke="var(--muted-foreground)"
              strokeDasharray="5 4"
              vectorEffect="non-scaling-stroke"
            />
            <polyline
              points={eLine}
              fill="none"
              stroke="var(--viz-1)"
              strokeWidth="2"
              vectorEffect="non-scaling-stroke"
            />
            <DecisionRules state={state} frame={frame} />
          </Panel>
          <div
            className="relative ml-[3.75rem] h-5 text-[11px] text-muted-foreground tabular-nums"
            aria-hidden
          >
            {niceTicks(0, nMax, 5).map((t) => (
              <span
                key={t}
                className="absolute -translate-x-1/2"
                style={{ left: `${frame.x(t)}%` }}
              >
                {fmtInt(t)}
              </span>
            ))}
          </div>
          <div className="text-center text-[11px] text-muted-foreground">pairs observed</div>
          {hp && (
            <div
              className="pointer-events-none absolute top-6 z-10 rounded-md border bg-popover px-2.5 py-1.5 text-xs shadow-md"
              style={{
                left: `calc(3.75rem + ${(Math.min(frame.x(hp.n), 70) / 100) * width + 8}px)`,
              }}
              role="status"
            >
              <div className="font-medium">pair {fmtInt(hp.n)}</div>
              <div className="tabular-nums">
                {fmtEstimate(cfg, hp.estimate)} [{fmtEstimate(cfg, hp.lower)},{" "}
                {fmtEstimate(cfg, hp.upper)}]
              </div>
              <div className="text-muted-foreground tabular-nums">
                e-value {fmtE(hp.log10_e)} (alert at {fmtE(threshold)})
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function HistoryTable({ state }: { state: ShMonitorState }) {
  const cfg = state.config
  return (
    <ScrollArea className="h-80 rounded-md border">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="text-right">Pairs</TableHead>
            <TableHead className="text-right">Estimate</TableHead>
            <TableHead className="text-right">Lower</TableHead>
            <TableHead className="text-right">Upper</TableHead>
            <TableHead className="text-right">e-value</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {state.history.map((p) => (
            <TableRow key={p.n}>
              <TableCell className="text-right tabular-nums">
                {fmtInt(p.n)}
                {p.n === state.alert_at && " (alert)"}
                {p.n === state.safe_at && " (safe)"}
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {fmtEstimate(cfg, p.estimate)}
              </TableCell>
              <TableCell className="text-right tabular-nums">{fmtEstimate(cfg, p.lower)}</TableCell>
              <TableCell className="text-right tabular-nums">{fmtEstimate(cfg, p.upper)}</TableCell>
              <TableCell className="text-right tabular-nums">{fmtE(p.log10_e)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </ScrollArea>
  )
}
