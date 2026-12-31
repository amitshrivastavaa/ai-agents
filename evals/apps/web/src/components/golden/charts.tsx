"use client"

/**
 * Small, purpose-built charts for Project 01, in plain HTML so they stay
 * crisp, responsive and accessible. Colors come from the validated viz
 * tokens in globals.css (--viz-*); text always uses text tokens, never the
 * series color. Every mark has a hover tooltip and every chart has a table
 * view elsewhere on the page (or is itself a labelled table).
 */
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"

const pct = new Intl.NumberFormat("en-US", { style: "percent", maximumFractionDigits: 1 })
const signedPct = new Intl.NumberFormat("en-US", {
  style: "percent",
  maximumFractionDigits: 1,
  signDisplay: "exceptZero",
})

// ── split composition: one segmented bar ──────────────────────────────────

const SPLIT_ORDER = ["dev", "test", "holdout", "train"] as const
const SPLIT_COLOR: Record<string, string> = {
  dev: "bg-viz-1",
  test: "bg-viz-2",
  holdout: "bg-viz-3",
  train: "bg-muted-foreground",
}

export function SplitBar({ bySplit }: { bySplit: Record<string, number> }) {
  const entries = SPLIT_ORDER.filter((s) => bySplit[s]).map((s) => [s, bySplit[s]] as const)
  const total = entries.reduce((acc, [, n]) => acc + n, 0)
  if (total === 0) return null
  return (
    <figure className="space-y-3" aria-label="Cases by split">
      <div className="flex h-3 w-full gap-0.5" role="img" aria-hidden>
        {entries.map(([split, n]) => (
          <Tooltip key={split}>
            <TooltipTrigger asChild>
              <div
                className={cn("h-full rounded-[4px]", SPLIT_COLOR[split])}
                style={{ width: `${(n / total) * 100}%` }}
              />
            </TooltipTrigger>
            <TooltipContent>
              {split}: {n} cases ({pct.format(n / total)})
            </TooltipContent>
          </Tooltip>
        ))}
      </div>
      <figcaption className="flex flex-wrap gap-x-5 gap-y-1 text-sm">
        {entries.map(([split, n]) => (
          <span key={split} className="inline-flex items-center gap-2">
            <span className={cn("size-2.5 rounded-[3px]", SPLIT_COLOR[split])} aria-hidden />
            <span className="capitalize">{split}</span>
            <span className="text-muted-foreground tabular-nums">
              {n} · {pct.format(n / total)}
            </span>
          </span>
        ))}
      </figcaption>
    </figure>
  )
}

// ── per-stratum interval chart: dot + CI whisker per row ──────────────────

export interface IntervalRow {
  label: string
  value: number
  lower: number
  upper: number
  n: number
}

const TICKS = [0, 0.25, 0.5, 0.75, 1]

function Grid() {
  return (
    <div className="pointer-events-none absolute inset-0" aria-hidden>
      {TICKS.map((t) => (
        <div
          key={t}
          className={cn("absolute inset-y-0 w-px", t === 0 ? "bg-viz-axis" : "bg-viz-grid")}
          style={{ left: `${t * 100}%` }}
        />
      ))}
    </div>
  )
}

function Axis({
  format = (t: number) => pct.format(t),
  ticks = TICKS,
  domain = [0, 1],
}: {
  format?: (t: number) => string
  ticks?: number[]
  domain?: [number, number]
}) {
  const [lo, hi] = domain
  return (
    <div className="relative h-4 text-[11px] text-muted-foreground tabular-nums" aria-hidden>
      {ticks.map((t) => (
        <span
          key={t}
          className="absolute -translate-x-1/2"
          style={{ left: `${((t - lo) / (hi - lo)) * 100}%` }}
        >
          {format(t)}
        </span>
      ))}
    </div>
  )
}

export function StratumIntervals({ rows }: { rows: IntervalRow[] }) {
  return (
    <div className="grid grid-cols-[minmax(8rem,auto)_1fr_auto] items-center gap-x-4">
      <div />
      <Axis />
      <div />
      {rows.map((r) => (
        <Tooltip key={r.label}>
          <TooltipTrigger asChild>
            <div className="col-span-3 grid grid-cols-subgrid items-center rounded-sm py-1 hover:bg-muted/50">
              <span className="truncate font-mono text-xs">{r.label}</span>
              <div className="relative h-5">
                <Grid />
                <div
                  className="absolute top-1/2 h-0.5 -translate-y-1/2 rounded-full bg-viz-1/60"
                  style={{ left: `${r.lower * 100}%`, width: `${(r.upper - r.lower) * 100}%` }}
                />
                <div
                  className="absolute top-1/2 size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-viz-1 ring-2 ring-card"
                  style={{ left: `${r.value * 100}%` }}
                />
              </div>
              <span className="w-28 text-right text-xs tabular-nums">
                {pct.format(r.value)} <span className="text-muted-foreground">n={r.n}</span>
              </span>
            </div>
          </TooltipTrigger>
          <TooltipContent side="left">
            <div className="font-mono">{r.label}</div>
            <div className="tabular-nums">
              {pct.format(r.value)} · 95% CI {pct.format(r.lower)}–{pct.format(r.upper)} · n=
              {r.n}
            </div>
          </TooltipContent>
        </Tooltip>
      ))}
    </div>
  )
}

// ── per-stratum deltas: diverging bars around zero ────────────────────────

export interface DeltaRow {
  label: string
  delta: number
  a: number
  b: number
  n: number
}

export function StratumDeltas({ rows }: { rows: DeltaRow[] }) {
  const extent = Math.max(0.05, ...rows.map((r) => Math.abs(r.delta)))
  const max = Math.min(1, Math.ceil(extent * 10) / 10)
  const ticks = [-max, -max / 2, 0, max / 2, max]
  const x = (v: number) => ((v + max) / (2 * max)) * 100
  return (
    <div className="grid grid-cols-[minmax(8rem,auto)_1fr_auto] items-center gap-x-4">
      <div />
      <Axis ticks={ticks} domain={[-max, max]} format={(t) => signedPct.format(t)} />
      <div />
      {rows.map((r) => {
        const left = Math.min(x(0), x(r.delta))
        const width = Math.abs(x(r.delta) - x(0))
        return (
          <Tooltip key={r.label}>
            <TooltipTrigger asChild>
              <div className="col-span-3 grid grid-cols-subgrid items-center rounded-sm py-1 hover:bg-muted/50">
                <span className="truncate font-mono text-xs">{r.label}</span>
                <div className="relative h-5">
                  <div className="pointer-events-none absolute inset-0" aria-hidden>
                    {ticks.map((t) => (
                      <div
                        key={t}
                        className={cn(
                          "absolute inset-y-0 w-px",
                          t === 0 ? "bg-viz-axis" : "bg-viz-grid",
                        )}
                        style={{ left: `${x(t)}%` }}
                      />
                    ))}
                  </div>
                  {r.delta !== 0 && (
                    <div
                      className={cn(
                        "absolute top-1/2 h-3 -translate-y-1/2",
                        r.delta > 0 ? "rounded-r-[4px] bg-viz-pos" : "rounded-l-[4px] bg-viz-neg",
                      )}
                      style={{ left: `${left}%`, width: `${width}%` }}
                    />
                  )}
                </div>
                <span className="w-16 text-right text-xs tabular-nums">
                  {signedPct.format(r.delta)}
                </span>
              </div>
            </TooltipTrigger>
            <TooltipContent side="left">
              <div className="font-mono">{r.label}</div>
              <div className="tabular-nums">
                {pct.format(r.a)} → {pct.format(r.b)} ({signedPct.format(r.delta)}, n={r.n})
              </div>
            </TooltipContent>
          </Tooltip>
        )
      })}
    </div>
  )
}
