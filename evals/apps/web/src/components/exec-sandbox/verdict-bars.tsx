"use client"

import { Table2 } from "lucide-react"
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
import type { EsVerdict } from "@/lib/api/client"
import { formatPercent } from "@/lib/format"

import { VERDICT_ORDER, VERDICTS } from "./primitives"

/**
 * How many candidates got each verdict: one hue, magnitude only. Identity is
 * the row label and icon, never colour.
 */
export function VerdictBars({ counts }: { counts: Record<string, number> }) {
  const [table, setTable] = useState(false)
  const rows = VERDICT_ORDER.map((v) => ({ v, n: counts[v] ?? 0 })).filter(
    (r) => r.n > 0 || r.v === "pass",
  )
  const total = rows.reduce((s, r) => s + r.n, 0)
  const max = Math.max(1, ...rows.map((r) => r.n))
  return (
    <figure className="space-y-3 rounded-lg border p-4">
      <figcaption className="flex items-start justify-between gap-2">
        <div>
          <div className="text-sm font-medium">Verdicts</div>
          <div className="text-xs text-muted-foreground">
            In the order the grader checks them; {total} candidates.
          </div>
        </div>
        <Button
          variant="outline"
          size="sm"
          aria-pressed={table}
          aria-label="Table view of verdicts"
          onClick={() => setTable((t) => !t)}
        >
          <Table2 />
          {table ? "Chart" : "Table"}
        </Button>
      </figcaption>
      {table ? (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Verdict</TableHead>
              <TableHead className="text-right">Candidates</TableHead>
              <TableHead className="text-right">Share</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((r) => (
              <TableRow key={r.v}>
                <TableCell>{VERDICTS[r.v].label}</TableCell>
                <TableCell className="text-right tabular-nums">{r.n}</TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatPercent(total ? r.n / total : 0)}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      ) : (
        <ul className="space-y-1.5" aria-label="Verdict counts">
          {rows.map((r) => (
            <VerdictBar key={r.v} verdict={r.v} n={r.n} max={max} total={total} />
          ))}
        </ul>
      )}
    </figure>
  )
}

function VerdictBar({
  verdict,
  n,
  max,
  total,
}: {
  verdict: EsVerdict
  n: number
  max: number
  total: number
}) {
  const meta = VERDICTS[verdict]
  const Icon = meta.icon
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <li className="grid grid-cols-[9rem_1fr_3rem] items-center gap-3 text-xs" tabIndex={0}>
          <span className="flex items-center gap-1.5 truncate">
            <Icon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
            {meta.label}
          </span>
          <span className="relative h-4 rounded-sm bg-viz-grid/60">
            <span
              className="absolute inset-y-0 left-0 rounded-r-[4px] bg-viz-1"
              style={{ width: `${(n / max) * 100}%` }}
            />
          </span>
          <span className="text-right font-medium tabular-nums">{n}</span>
        </li>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs">
        <div className="font-medium">
          {meta.label}: {n} ({formatPercent(total ? n / total : 0)})
        </div>
        <div>{meta.help}</div>
      </TooltipContent>
    </Tooltip>
  )
}
