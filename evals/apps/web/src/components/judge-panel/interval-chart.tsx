"use client"

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"

export interface IntervalPoint {
  value: number
  lower?: number
  upper?: number
  /** "hollow" for a before/raw value, "solid" for after/corrected. */
  style: "hollow" | "solid"
  label: string
}

export interface IntervalRow {
  key: string
  label: string
  points: IntervalPoint[]
  note?: string
}

/** Ticks on a "nice" step covering [lo, hi]. */
export function niceTicks(lo: number, hi: number, target = 5) {
  const raw = (hi - lo) / target
  const mag = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw
  const out: number[] = []
  for (let t = Math.ceil(lo / step) * step; t <= hi + step * 1e-6; t += step)
    out.push(+t.toFixed(6))
  return out
}

/**
 * Rows of point estimates with intervals on one shared axis, a vertical
 * reference line (zero, or 50%), and the value printed at the right.
 */
export function IntervalChart({
  rows,
  reference,
  referenceLabel,
  format,
  ariaLabel,
  domain,
}: {
  rows: readonly IntervalRow[]
  reference: number
  referenceLabel: string
  format: (v: number) => string
  ariaLabel: string
  domain?: [number, number]
}) {
  const vals = rows.flatMap((r) =>
    r.points.flatMap((p) => [p.value, p.lower ?? p.value, p.upper ?? p.value]),
  )
  vals.push(reference)
  const span = Math.max(...vals) - Math.min(...vals) || 1
  const lo = domain?.[0] ?? Math.min(...vals) - span * 0.08
  const hi = domain?.[1] ?? Math.max(...vals) + span * 0.08
  const pos = (v: number) => `${((Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo)) * 100}%`
  const ticks = niceTicks(lo, hi)
  return (
    <div className="space-y-0.5" role="img" aria-label={ariaLabel}>
      {rows.map((r) => (
        <Tooltip key={r.key}>
          <TooltipTrigger asChild>
            <div
              className="grid grid-cols-[minmax(7rem,12rem)_1fr_6.5rem] items-center gap-3 rounded px-1 py-1.5 hover:bg-muted/60"
              tabIndex={0}
            >
              <span className="truncate text-sm">{r.label}</span>
              <div className="relative h-6">
                <div className="absolute inset-x-0 top-1/2 h-px bg-viz-grid" />
                <div
                  className="absolute inset-y-0 w-px -translate-x-1/2 bg-foreground/50"
                  style={{ left: pos(reference) }}
                />
                {r.points.map((p, i) => {
                  const y = r.points.length > 1 ? (i === 0 ? "30%" : "70%") : "50%"
                  return (
                    <div key={p.label}>
                      {p.lower != null && p.upper != null && (
                        <div
                          className={cn(
                            "absolute h-0.5 -translate-y-1/2",
                            p.style === "solid" ? "bg-viz-1" : "bg-muted-foreground/60",
                          )}
                          style={{
                            top: y,
                            left: pos(p.lower),
                            width: `calc(${pos(p.upper)} - ${pos(p.lower)})`,
                          }}
                        />
                      )}
                      <div
                        className={cn(
                          "absolute size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full ring-2 ring-background",
                          p.style === "solid"
                            ? "bg-viz-1"
                            : "border-2 border-muted-foreground bg-background",
                        )}
                        style={{ top: y, left: pos(p.value) }}
                      />
                    </div>
                  )
                })}
              </div>
              <span className="text-right text-xs tabular-nums">
                {r.points.map((p) => format(p.value)).join(" → ")}
              </span>
            </div>
          </TooltipTrigger>
          <TooltipContent className="text-xs">
            <div className="font-medium">{r.label}</div>
            {r.points.map((p) => (
              <div key={p.label}>
                {p.label}: {format(p.value)}
                {p.lower != null && p.upper != null && ` [${format(p.lower)}, ${format(p.upper)}]`}
              </div>
            ))}
            {r.note && <div className="text-muted-foreground">{r.note}</div>}
          </TooltipContent>
        </Tooltip>
      ))}
      <div className="grid grid-cols-[minmax(7rem,12rem)_1fr_6.5rem] gap-3 px-1">
        <span />
        <div className="relative h-4 text-[10px] text-muted-foreground">
          {ticks.map((t) => (
            <span
              key={t}
              className="absolute -translate-x-1/2 tabular-nums"
              style={{ left: pos(t) }}
            >
              {format(t)}
            </span>
          ))}
        </div>
        <span className="text-[10px] text-muted-foreground">{referenceLabel}</span>
      </div>
    </div>
  )
}
