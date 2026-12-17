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
import type { DmFinal } from "@/lib/api/client"

import { fmtK, fmtSigned } from "./primitives"

const LO = -0.5
const HI = 1
const pos = (v: number) => `${((Math.min(HI, Math.max(LO, v)) - LO) / (HI - LO)) * 100}%`
const TICKS = [-0.5, 0, 0.5, 1]

/**
 * Per criterion: κ (judge vs expert consensus) under v1 and under the final
 * rubric on the held-out test items, with the experts' agreement among
 * themselves (ordinal α) for reference.
 */
export function KappaChart({ rows }: { rows: readonly DmFinal[] }) {
  const [table, setTable] = useState(false)
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
          <span className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-full border-2 border-muted-foreground bg-background" />
            v1
          </span>
          <span className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-full bg-viz-1" />
            final rubric
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-3 w-0.5 bg-foreground/60" />
            experts&apos; α (annotator vs annotator)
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
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Criterion</TableHead>
              <TableHead className="text-right">κ v1</TableHead>
              <TableHead className="text-right">κ final</TableHead>
              <TableHead className="text-right">Experts&apos; α</TableHead>
              <TableHead className="text-right">n</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((r) => (
              <TableRow key={r.criterion}>
                <TableCell>{r.criterion}</TableCell>
                <TableCell className="text-right tabular-nums">{fmtK(r.kappa_v1)}</TableCell>
                <TableCell className="text-right tabular-nums">{fmtK(r.kappa_final)}</TableCell>
                <TableCell className="text-right tabular-nums">
                  {fmtK(r.human_alpha?.value)}
                </TableCell>
                <TableCell className="text-right tabular-nums">{r.n}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      ) : (
        <div className="space-y-1" role="img" aria-label="κ by criterion, v1 against final rubric">
          {rows.map((r) => (
            <Tooltip key={r.criterion}>
              <TooltipTrigger asChild>
                <div
                  className="grid grid-cols-[7.5rem_1fr] items-center gap-3 rounded px-1 py-1.5 hover:bg-muted/60"
                  tabIndex={0}
                >
                  <span className="truncate text-sm">{r.criterion}</span>
                  <div className="relative h-5">
                    <div className="absolute inset-x-0 top-1/2 h-px bg-viz-grid" />
                    <div
                      className="absolute top-1/2 h-0.5 -translate-y-1/2 bg-viz-1/40"
                      style={{
                        left: pos(Math.min(r.kappa_v1, r.kappa_final)),
                        width: `calc(${pos(Math.max(r.kappa_v1, r.kappa_final))} - ${pos(
                          Math.min(r.kappa_v1, r.kappa_final),
                        )})`,
                      }}
                    />
                    {r.human_alpha && (
                      <div
                        className="absolute top-0 h-5 w-0.5 -translate-x-1/2 bg-foreground/60"
                        style={{ left: pos(r.human_alpha.value) }}
                      />
                    )}
                    <div
                      className="absolute top-1/2 size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-muted-foreground bg-background"
                      style={{ left: pos(r.kappa_v1) }}
                    />
                    <div
                      className="absolute top-1/2 size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-viz-1 ring-2 ring-background"
                      style={{ left: pos(r.kappa_final) }}
                    />
                  </div>
                </div>
              </TooltipTrigger>
              <TooltipContent className="text-xs">
                <div className="font-medium">{r.criterion}</div>
                <div>
                  κ {fmtK(r.kappa_v1)} → {fmtK(r.kappa_final)} (lift {fmtSigned(r.lift.value)}, 95%
                  [{fmtSigned(r.lift.lower)}, {fmtSigned(r.lift.upper)}])
                </div>
                <div>
                  Experts&apos; α {fmtK(r.human_alpha?.value)} · n = {r.n} test items
                </div>
              </TooltipContent>
            </Tooltip>
          ))}
          <div className="grid grid-cols-[7.5rem_1fr] gap-3 px-1">
            <span />
            <div className="relative h-4 text-[10px] text-muted-foreground">
              {TICKS.map((t) => (
                <span key={t} className="absolute -translate-x-1/2" style={{ left: pos(t) }}>
                  {t.toFixed(1)}
                </span>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
