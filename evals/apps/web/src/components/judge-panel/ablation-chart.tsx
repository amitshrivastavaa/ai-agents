"use client"

import { useState } from "react"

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
import type { JpAblationRow } from "@/lib/api/client"
import { cn } from "@/lib/utils"

import { fmtInterval, fmtK, fmtPct, fmtSigned } from "./primitives"

/** The x-range covers every interval, padded, and always includes the experts' band. */
export function axisRange(rows: readonly JpAblationRow[], ref?: { lower: number; upper: number }) {
  const vals: number[] = []
  for (const r of rows)
    if (r.kappa) vals.push(r.kappa.panel_vs_experts.lower, r.kappa.panel_vs_experts.upper)
  if (ref) vals.push(ref.lower, ref.upper)
  if (!vals.length) return { lo: 0, hi: 1 }
  const lo = Math.max(-1, Math.floor((Math.min(...vals) - 0.02) * 20) / 20)
  const hi = Math.min(1, Math.ceil((Math.max(...vals) + 0.02) * 20) / 20)
  return { lo, hi: hi > lo ? hi : lo + 0.1 }
}

/**
 * κ with an individual expert (test split, 95% bootstrap interval) for every
 * single judge and every panel variant, against the experts' κ with each other.
 */
export function AblationChart({ rows }: { rows: readonly JpAblationRow[] }) {
  const [table, setTable] = useState(false)
  const experts = rows.find((r) => r.kappa)?.kappa?.experts_vs_experts
  const { lo, hi } = axisRange(rows, experts ?? undefined)
  const pos = (v: number) => `${((Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo)) * 100}%`
  const ticks: number[] = []
  const step = hi - lo > 0.4 ? 0.1 : 0.05
  for (let t = Math.ceil(lo / step) * step; t <= hi + 1e-9; t += step) ticks.push(+t.toFixed(2))

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
          <span className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-full border-2 border-muted-foreground bg-background" />
            single judge, raw
          </span>
          <span className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-full bg-viz-1" />
            panel
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-3 w-3 rounded-sm bg-foreground/10 ring-1 ring-foreground/40" />
            experts with each other (95% band)
          </span>
        </div>
        <Button
          variant="outline"
          size="sm"
          aria-pressed={table}
          onClick={() => setTable((t) => !t)}
        >
          {table ? "Show chart" : "Show table"}
        </Button>
      </div>
      {table ? (
        <div className="w-0 min-w-full overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Scorer</TableHead>
                <TableHead className="text-right">κ with an expert</TableHead>
                <TableHead className="text-right">95% interval</TableHead>
                <TableHead className="text-right">minus experts</TableHead>
                <TableHead className="text-right">κ with consensus</TableHead>
                <TableHead className="text-right">exact agreement</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((r) => (
                <TableRow key={r.id}>
                  <TableCell>{r.label}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {fmtK(r.kappa?.panel_vs_experts.value)}
                  </TableCell>
                  <TableCell className="text-right text-xs text-muted-foreground tabular-nums">
                    {fmtInterval(r.kappa?.panel_vs_experts)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {fmtSigned(r.kappa?.difference.value)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {fmtK(r.kappa_vs_consensus)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {fmtPct(r.exact_agreement, 1)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      ) : (
        <div
          className="space-y-0.5"
          role="img"
          aria-label="Quadratic-weighted κ with an individual expert for each judge and panel variant, against the experts' κ with each other"
        >
          {rows.map((r) => {
            const k = r.kappa?.panel_vs_experts
            const panel = !r.id.startsWith("judge:")
            return (
              <Tooltip key={r.id}>
                <TooltipTrigger asChild>
                  <div
                    className="grid grid-cols-[minmax(9rem,18rem)_1fr_3.5rem] items-center gap-3 rounded px-1 py-1.5 hover:bg-muted/60"
                    tabIndex={0}
                  >
                    <span className={cn("truncate text-sm", panel && "font-medium")}>
                      {r.label}
                    </span>
                    <div className="relative h-5">
                      <div className="absolute inset-x-0 top-1/2 h-px bg-viz-grid" />
                      {experts && (
                        <div
                          className="absolute inset-y-0 bg-foreground/10"
                          style={{
                            left: pos(experts.lower),
                            width: `calc(${pos(experts.upper)} - ${pos(experts.lower)})`,
                          }}
                        />
                      )}
                      {experts && (
                        <div
                          className="absolute inset-y-0 w-px -translate-x-1/2 bg-foreground/50"
                          style={{ left: pos(experts.value) }}
                        />
                      )}
                      {k && (
                        <>
                          <div
                            className={cn(
                              "absolute top-1/2 h-0.5 -translate-y-1/2",
                              panel ? "bg-viz-1" : "bg-muted-foreground/60",
                            )}
                            style={{
                              left: pos(k.lower),
                              width: `calc(${pos(k.upper)} - ${pos(k.lower)})`,
                            }}
                          />
                          <div
                            className={cn(
                              "absolute top-1/2 size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full ring-2 ring-background",
                              panel ? "bg-viz-1" : "border-2 border-muted-foreground bg-background",
                            )}
                            style={{ left: pos(k.value) }}
                          />
                        </>
                      )}
                    </div>
                    <span className="text-right text-xs tabular-nums">{fmtK(k?.value)}</span>
                  </div>
                </TooltipTrigger>
                <TooltipContent className="text-xs">
                  <div className="font-medium">{r.label}</div>
                  <div>
                    κ {fmtK(k?.value)} {fmtInterval(k)} · experts {fmtK(experts?.value)}
                  </div>
                  <div>
                    difference {fmtSigned(r.kappa?.difference.value)}{" "}
                    {fmtInterval(r.kappa?.difference, (v) => fmtSigned(v))}
                  </div>
                </TooltipContent>
              </Tooltip>
            )
          })}
          <div className="grid grid-cols-[minmax(9rem,18rem)_1fr_3.5rem] gap-3 px-1">
            <span />
            <div className="relative h-4 text-[10px] text-muted-foreground">
              {ticks.map((t) => (
                <span
                  key={t}
                  className="absolute -translate-x-1/2 tabular-nums"
                  style={{ left: pos(t) }}
                >
                  {t.toFixed(2)}
                </span>
              ))}
            </div>
            <span />
          </div>
        </div>
      )}
    </div>
  )
}
