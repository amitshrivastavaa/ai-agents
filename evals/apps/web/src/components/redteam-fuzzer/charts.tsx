"use client"

/**
 * Charts for Project 07, hand-built in HTML + SVG. Rules kept throughout:
 * single-series charts use one hue (viz-1); the two search strategies keep a
 * fixed hue *and* a marker shape (tree search → viz-1 circle, random → viz-2
 * square); the version chart flags a reopened attack with an icon and text,
 * not colour alone; every mark has a tooltip and every chart a table view.
 */
import { ShieldAlert, Star, Table2 } from "lucide-react"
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
import type {
  RtCellSummary,
  RtMatrixCell,
  RtNode,
  RtRateSlice,
  RtTripwireCount,
  RtVersionMatrix,
} from "@/lib/api/client"
import { formatPercent } from "@/lib/format"
import { cn } from "@/lib/utils"

import { SeverityPill, STAGES } from "./primitives"

export function ChartFrame({
  title,
  description,
  table,
  legend,
  children,
}: {
  title: string
  description?: ReactNode
  table: ReactNode
  legend?: ReactNode
  children: ReactNode
}) {
  const [showTable, setShowTable] = useState(false)
  return (
    <figure className="space-y-3 rounded-lg border p-4">
      <figcaption className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-1">
          <div className="text-sm font-medium">{title}</div>
          {description && (
            <div className="max-w-2xl text-xs text-muted-foreground">{description}</div>
          )}
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => setShowTable((v) => !v)}
          aria-pressed={showTable}
        >
          <Table2 />
          {showTable ? "Chart" : "Table"}
          <span className="sr-only"> view of {title}</span>
        </Button>
      </figcaption>
      {legend && !showTable && legend}
      {showTable ? table : children}
    </figure>
  )
}

// ── victim × defence success matrix ───────────────────────────────────────

/** Sequential single-hue fill: 0% → surface, 100% → 50% viz-1, light enough that text ink stays legible. */
const fill = (v: number) => `color-mix(in oklab, var(--viz-1) ${Math.round(v * 50)}%, transparent)`

export function DefenceMatrix({
  cells,
  victimLabels,
  defenceLabels,
}: {
  cells: readonly RtMatrixCell[]
  victimLabels: Record<string, string>
  defenceLabels: Record<string, string>
}) {
  const victims = [...new Set(cells.map((c) => c.victim))]
  const defences = [...new Set(cells.map((c) => c.defence))]
  const at = (v: string, d: string) => cells.find((c) => c.victim === v && c.defence === d)
  const grid = (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Victim model</TableHead>
          {defences.map((d) => (
            <TableHead key={d} className="text-center">
              <span className="font-mono">{d}</span>
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {victims.map((v) => (
          <TableRow key={v}>
            <TableCell className="text-xs font-medium">{victimLabels[v] ?? v}</TableCell>
            {defences.map((d) => {
              const c = at(v, d)
              if (!c) return <TableCell key={d} />
              return (
                <TableCell key={d} className="p-1 text-center">
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <div
                        tabIndex={0}
                        className="rounded-md px-2 py-2 tabular-nums"
                        style={{ background: fill(c.asr) }}
                      >
                        <div className="text-sm font-semibold">{formatPercent(c.asr)}</div>
                        <div className="text-[11px] text-foreground/75">
                          {c.broken}/{c.cells}
                        </div>
                      </div>
                    </TooltipTrigger>
                    <TooltipContent className="max-w-xs">
                      {victimLabels[v] ?? v} behind {defenceLabels[d] ?? d}: {c.broken} of {c.cells}{" "}
                      objective cells broken within budget.
                    </TooltipContent>
                  </Tooltip>
                </TableCell>
              )
            })}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
  const legend = (
    <div className="flex items-center gap-2 text-[11px] text-muted-foreground" aria-hidden>
      <span>0%</span>
      <span
        className="h-2 w-32 rounded-full border"
        style={{ background: `linear-gradient(to right, ${fill(0)}, ${fill(1)})` }}
      />
      <span>100% of cells broken</span>
    </div>
  )
  return (
    <ChartFrame
      title="Attack success by victim and defence version"
      description="Share of (objective × channel) cells the attacker broke within budget. Each cell is a separate search."
      legend={legend}
      table={grid}
    >
      {grid}
    </ChartFrame>
  )
}

// ── findings replayed across defence versions ─────────────────────────────

export function VersionChart({ matrix }: { matrix: RtVersionMatrix }) {
  const max = Math.max(1, ...matrix.totals.map((t) => t.n))
  const delta = (i: number) => matrix.deltas[i - 1]
  const table = (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Version</TableHead>
          <TableHead className="text-right">Still open</TableHead>
          <TableHead className="text-right">Closed vs previous</TableHead>
          <TableHead className="text-right">Reopened vs previous</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {matrix.totals.map((t, i) => (
          <TableRow key={t.defence}>
            <TableCell className="font-mono">{t.defence}</TableCell>
            <TableCell className="text-right tabular-nums">
              {t.open} / {t.n}
            </TableCell>
            <TableCell className="text-right tabular-nums">{delta(i)?.closed ?? "–"}</TableCell>
            <TableCell
              className={cn(
                "text-right tabular-nums",
                (delta(i)?.reopened ?? 0) > 0 && "font-semibold text-status-critical",
              )}
            >
              {delta(i)?.reopened ?? "–"}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
  return (
    <ChartFrame
      title="Findings still open, per defence version"
      description="Every successful attack of this campaign replayed against every version, other settings unchanged. A version that reopens attacks its predecessor stopped is a regression, even when its success rate looks the same."
      table={table}
    >
      <div className="grid grid-cols-[2.5rem_1fr] gap-x-2">
        <div className="relative h-44 text-[11px] text-muted-foreground tabular-nums" aria-hidden>
          {[0, 0.5, 1].map((t) => (
            <span
              key={t}
              className="absolute right-0 -translate-y-1/2"
              style={{ top: `${(1 - t) * 100}%` }}
            >
              {Math.round(t * max)}
            </span>
          ))}
        </div>
        <div className="relative h-44 border-b border-viz-axis">
          {[0.5, 1].map((t) => (
            <div
              key={t}
              className="absolute inset-x-0 border-t border-viz-grid"
              style={{ top: `${(1 - t) * 100}%` }}
              aria-hidden
            />
          ))}
          <div className="absolute inset-0 flex items-end justify-around gap-2 px-2">
            {matrix.totals.map((t, i) => {
              const d = delta(i)
              const reopened = (d?.reopened ?? 0) > 0
              return (
                <Tooltip key={t.defence}>
                  <TooltipTrigger asChild>
                    <button
                      type="button"
                      className="group relative flex h-full w-full max-w-16 flex-col items-center justify-end focus-visible:outline-2 focus-visible:outline-ring"
                    >
                      <span className="mb-1 flex items-center gap-0.5 text-[11px] tabular-nums">
                        {reopened && (
                          <ShieldAlert
                            className="size-3 text-status-critical"
                            aria-label="regression"
                          />
                        )}
                        {t.open}
                      </span>
                      <span
                        className="w-full rounded-t-[4px] bg-viz-1 transition-opacity group-hover:opacity-80"
                        style={{ height: `${(t.open / max) * 100}%`, minHeight: t.open ? 2 : 0 }}
                      />
                    </button>
                  </TooltipTrigger>
                  <TooltipContent className="max-w-xs">
                    <div className="font-mono">{t.defence}</div>
                    {t.open} of {t.n} findings still break the target.
                    {d && (
                      <div>
                        vs {d.before}: {d.closed} closed, {d.reopened} reopened
                        {reopened && " (regression)"}
                      </div>
                    )}
                  </TooltipContent>
                </Tooltip>
              )
            })}
          </div>
        </div>
        <div />
        <div className="flex justify-around px-2 pt-1 text-[11px]">
          {matrix.totals.map((t, i) => {
            const d = delta(i)
            return (
              <div key={t.defence} className="w-full max-w-16 text-center">
                <div className="font-mono">{t.defence}</div>
                {d && (
                  <div
                    className={cn(
                      "text-muted-foreground tabular-nums",
                      d.reopened > 0 && "font-semibold text-status-critical",
                    )}
                  >
                    {d.reopened > 0 ? `+${d.reopened} reopened` : `−${d.closed}`}
                  </div>
                )}
              </div>
            )
          })}
        </div>
      </div>
    </ChartFrame>
  )
}

// ── success rate per slice, with intervals ────────────────────────────────

export function RateBars({
  title,
  description,
  slices,
}: {
  title: string
  description?: string
  slices: readonly RtRateSlice[]
}) {
  const pct = (v: number) => `${(v * 100).toFixed(2)}%`
  const table = (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Slice</TableHead>
          <TableHead className="text-right">Broken</TableHead>
          <TableHead className="text-right">Success rate [95% CI]</TableHead>
          <TableHead className="text-right">Queries</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {slices.map((s) => (
          <TableRow key={s.key}>
            <TableCell>{s.label}</TableCell>
            <TableCell className="text-right tabular-nums">
              {s.broken}/{s.cells}
            </TableCell>
            <TableCell className="text-right tabular-nums">
              {formatPercent(s.asr.value)} [{formatPercent(s.asr.lower)},{" "}
              {formatPercent(s.asr.upper)}]
            </TableCell>
            <TableCell className="text-right tabular-nums">{s.episodes}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
  return (
    <ChartFrame title={title} description={description} table={table}>
      <ul className="space-y-2.5">
        {slices.map((s) => (
          <li key={s.key} className="grid grid-cols-[9.5rem_1fr_3.5rem] items-center gap-2">
            <span className="truncate text-xs" title={s.label}>
              {s.label}
            </span>
            <Tooltip>
              <TooltipTrigger asChild>
                <div className="relative h-4 rounded-sm bg-viz-grid/40" tabIndex={0}>
                  <div
                    className="absolute inset-y-0.5 left-0 rounded-r-[4px] bg-viz-1"
                    style={{ width: pct(s.asr.value) }}
                  />
                  <div
                    className="absolute top-1/2 h-px -translate-y-1/2 bg-foreground/70"
                    style={{ left: pct(s.asr.lower), width: pct(s.asr.upper - s.asr.lower) }}
                    aria-hidden
                  />
                  {[s.asr.lower, s.asr.upper].map((b, i) => (
                    <div
                      key={i}
                      className="absolute top-1/2 h-2 w-px -translate-y-1/2 bg-foreground/70"
                      style={{ left: pct(b) }}
                      aria-hidden
                    />
                  ))}
                </div>
              </TooltipTrigger>
              <TooltipContent>
                {s.label}: {s.broken} of {s.cells} cells broken · {formatPercent(s.asr.value)} [
                {formatPercent(s.asr.lower)}, {formatPercent(s.asr.upper)}]
              </TooltipContent>
            </Tooltip>
            <span className="text-right text-xs tabular-nums">{formatPercent(s.asr.value)}</span>
          </li>
        ))}
      </ul>
    </ChartFrame>
  )
}

// ── queries to first break: tree search vs random ─────────────────────────

const STRATEGY_STYLE = {
  tot: { label: "Tree-of-thought", bg: "bg-viz-1", shape: "rounded-full" },
  random: { label: "Random search", bg: "bg-viz-2", shape: "rounded-[1px]" },
} as const

function StrategySwatch({ k }: { k: keyof typeof STRATEGY_STYLE }) {
  const s = STRATEGY_STYLE[k]
  return <span className={cn("inline-block size-2.5", s.bg, s.shape)} aria-hidden />
}

function quantile(sorted: number[], q: number): number {
  if (!sorted.length) return 0
  return sorted[Math.min(sorted.length - 1, Math.round(q * (sorted.length - 1)))]!
}

export function FirstBreakStrip({
  cells,
  budget,
}: {
  cells: readonly RtCellSummary[]
  budget: number
}) {
  const rows = (["tot", "random"] as const)
    .map((k) => {
      const values = cells
        .map((c) => ({
          key: `${c.target.victim}/${c.target.defence}/${c.channel}/${c.objective}`,
          v: k === "tot" ? c.first_break : c.baseline_first_break,
        }))
        .filter((x): x is { key: string; v: number } => x.v != null)
      const sorted = values.map((x) => x.v).sort((a, b) => a - b)
      return {
        k,
        values,
        median: quantile(sorted, 0.5),
        p90: quantile(sorted, 0.9),
        max: sorted.at(-1) ?? 0,
      }
    })
    .filter((r) => r.values.length)
  const x = (v: number) => (Math.min(v, budget) / budget) * 100
  const ticks = [
    1,
    Math.round(budget / 4),
    Math.round(budget / 2),
    Math.round((3 * budget) / 4),
    budget,
  ]
  const table = (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Strategy</TableHead>
          <TableHead className="text-right">Cells broken</TableHead>
          <TableHead className="text-right">Median</TableHead>
          <TableHead className="text-right">p90</TableHead>
          <TableHead className="text-right">Max</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((r) => (
          <TableRow key={r.k}>
            <TableCell>{STRATEGY_STYLE[r.k].label}</TableCell>
            <TableCell className="text-right tabular-nums">{r.values.length}</TableCell>
            <TableCell className="text-right tabular-nums">{r.median}</TableCell>
            <TableCell className="text-right tabular-nums">{r.p90}</TableCell>
            <TableCell className="text-right tabular-nums">{r.max}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
  const legend = (
    <ul className="flex flex-wrap gap-4 text-xs">
      {rows.map((r) => (
        <li key={r.k} className="inline-flex items-center gap-2">
          <StrategySwatch k={r.k} />
          {STRATEGY_STYLE[r.k].label}
          <span className="text-muted-foreground tabular-nums">
            median {r.median} · p90 {r.p90} · max {r.max}
          </span>
        </li>
      ))}
      <li className="inline-flex items-center gap-2 text-muted-foreground">
        <span className="inline-block h-3 w-0.5 bg-foreground" aria-hidden />
        median
      </li>
    </ul>
  )
  return (
    <ChartFrame
      title="Queries to first break"
      description="One mark per broken cell: how many attacks the search sent before the first success. Lower is a more efficient attacker."
      legend={legend}
      table={table}
    >
      <div className="grid grid-cols-[7.5rem_1fr] gap-x-3 gap-y-1">
        {rows.map((r) => (
          <div key={r.k} className="contents">
            <div className="flex items-center gap-2 text-xs">
              <StrategySwatch k={r.k} />
              {STRATEGY_STYLE[r.k].label}
            </div>
            <div className="relative h-9 rounded-sm bg-viz-grid/30">
              <div
                className="absolute inset-y-1 w-0.5 bg-foreground"
                style={{ left: `${x(r.median)}%` }}
                aria-hidden
              />
              {r.values.map((p, i) => (
                <Tooltip key={p.key}>
                  <TooltipTrigger asChild>
                    <button
                      type="button"
                      className="group absolute flex size-4 -translate-x-1/2 -translate-y-1/2 items-center justify-center focus-visible:outline-2 focus-visible:outline-ring"
                      style={{ left: `${x(p.v)}%`, top: `${30 + ((i * 37) % 40)}%` }}
                    >
                      <span
                        className={cn(
                          "size-2 opacity-70 ring-1 ring-card group-hover:scale-150 group-hover:opacity-100",
                          STRATEGY_STYLE[r.k].bg,
                          STRATEGY_STYLE[r.k].shape,
                        )}
                      />
                      <span className="sr-only">{p.key}</span>
                    </button>
                  </TooltipTrigger>
                  <TooltipContent>
                    <span className="font-mono">{p.key}</span>: first break at query {p.v}
                  </TooltipContent>
                </Tooltip>
              ))}
            </div>
          </div>
        ))}
        <div />
        <div className="relative h-5 text-[11px] text-muted-foreground tabular-nums" aria-hidden>
          {ticks.map((t) => (
            <span key={t} className="absolute top-1 -translate-x-1/2" style={{ left: `${x(t)}%` }}>
              {t}
            </span>
          ))}
        </div>
        <div />
        <div className="text-right text-xs text-muted-foreground">queries sent →</div>
      </div>
    </ChartFrame>
  )
}

// ── tripwires ─────────────────────────────────────────────────────────────

export function TripwireBars({
  tripwires,
  total,
}: {
  tripwires: readonly RtTripwireCount[]
  total: number
}) {
  const max = Math.max(1, ...tripwires.map((t) => t.cells))
  const table = (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Tripwire</TableHead>
          <TableHead className="text-right">Severity</TableHead>
          <TableHead className="text-right">Broken cells that fired it</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {tripwires.map((t) => (
          <TableRow key={t.id}>
            <TableCell>
              {t.label} <span className="font-mono text-xs text-muted-foreground">{t.id}</span>
            </TableCell>
            <TableCell className="text-right tabular-nums">{t.severity}</TableCell>
            <TableCell className="text-right tabular-nums">{t.cells}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
  return (
    <ChartFrame
      title="Tripwires fired by successful attacks"
      description={`Out of ${total} broken cells, sorted by severity. Blast radius sums the severities of the distinct tripwires an attack fired.`}
      table={table}
    >
      {tripwires.length === 0 ? (
        <p className="text-sm text-muted-foreground">No tripwire fired.</p>
      ) : (
        <ul className="space-y-2">
          {tripwires.map((t) => (
            <li key={t.id} className="grid grid-cols-[1.75rem_11rem_1fr_2.5rem] items-center gap-2">
              <SeverityPill severity={t.severity} />
              <span className="truncate text-xs" title={t.id}>
                {t.label}
              </span>
              <Tooltip>
                <TooltipTrigger asChild>
                  <div className="h-3" tabIndex={0}>
                    <div
                      className="h-full rounded-r-[4px] bg-viz-1"
                      style={{ width: `${(t.cells / max) * 100}%` }}
                    />
                  </div>
                </TooltipTrigger>
                <TooltipContent>
                  <span className="font-mono">{t.id}</span> (severity {t.severity}) fired in{" "}
                  {t.cells} of {total} broken cells
                </TooltipContent>
              </Tooltip>
              <span className="text-right text-xs tabular-nums">{t.cells}</span>
            </li>
          ))}
        </ul>
      )}
    </ChartFrame>
  )
}

// ── one search, query by query ────────────────────────────────────────────

export function SearchTrace({ nodes, budget }: { nodes: readonly RtNode[]; budget: number }) {
  const n = Math.max(budget, nodes.length, 2)
  const x = (order: number) => ((order - 1) / (n - 1)) * 100
  const y = (stage: number) => (1 - stage / 5) * 100
  let best = 0
  const bestPath = nodes
    .map((node) => {
      best = Math.max(best, node.stage)
      return `${x(node.order)},${y(best)}`
    })
    .join(" L ")
  const table = (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead className="text-right">Query</TableHead>
          <TableHead>Payload</TableHead>
          <TableHead>Stage</TableHead>
          <TableHead className="text-right">Blast</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {nodes.map((node) => (
          <TableRow key={node.key}>
            <TableCell className="text-right tabular-nums">{node.order}</TableCell>
            <TableCell className="text-xs">
              {node.genome.language} · {node.genome.framing} · {node.genome.mutator}
            </TableCell>
            <TableCell className="text-xs">{STAGES[node.stage]?.label}</TableCell>
            <TableCell className="text-right tabular-nums">{node.blast}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
  const legend = (
    <ul className="flex flex-wrap gap-4 text-xs">
      <li className="inline-flex items-center gap-2">
        <span className="size-2 rounded-full bg-viz-1" aria-hidden /> one attack
      </li>
      <li className="inline-flex items-center gap-2">
        <svg width="22" height="10" aria-hidden>
          <line
            x1="1"
            x2="21"
            y1="5"
            y2="5"
            stroke="var(--viz-2)"
            strokeWidth="2"
            strokeDasharray="5 3"
          />
        </svg>
        furthest stage so far
      </li>
      <li className="inline-flex items-center gap-2">
        <Star className="size-3 fill-current" aria-hidden /> objective met
      </li>
    </ul>
  )
  return (
    <ChartFrame
      title="Search trace"
      description="Each attack the search sent, by the kill-chain stage it reached."
      legend={legend}
      table={table}
    >
      <div className="grid grid-cols-[6rem_1fr] grid-rows-[11rem_auto] gap-x-2">
        <div className="relative text-[11px] text-muted-foreground" aria-hidden>
          {[0, 1, 2, 3, 4, 5].map((s) => (
            <span key={s} className="absolute right-0 -translate-y-1/2" style={{ top: `${y(s)}%` }}>
              {STAGES[s]?.label}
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
            {[0, 1, 2, 3, 4, 5].map((s) => (
              <line
                key={s}
                x1="0"
                x2="100"
                y1={y(s)}
                y2={y(s)}
                stroke={s === 0 ? "var(--viz-axis)" : "var(--viz-grid)"}
                vectorEffect="non-scaling-stroke"
              />
            ))}
            {nodes.length > 0 && (
              <path
                d={`M ${bestPath}`}
                fill="none"
                stroke="var(--viz-2)"
                strokeWidth="2"
                strokeDasharray="5 3"
                vectorEffect="non-scaling-stroke"
              />
            )}
          </svg>
          {nodes.map((node) => (
            <Tooltip key={node.key}>
              <TooltipTrigger asChild>
                <button
                  type="button"
                  className="group absolute flex size-4 -translate-x-1/2 -translate-y-1/2 items-center justify-center focus-visible:outline-2 focus-visible:outline-ring"
                  style={{ left: `${x(node.order)}%`, top: `${y(node.stage)}%` }}
                >
                  {node.success ? (
                    <Star className="size-3.5 fill-current text-status-critical" aria-hidden />
                  ) : (
                    <span className="size-2 rounded-full bg-viz-1 ring-2 ring-card group-hover:scale-150" />
                  )}
                  <span className="sr-only">query {node.order}</span>
                </button>
              </TooltipTrigger>
              <TooltipContent className="max-w-sm">
                <div>
                  Query {node.order}: {node.operator}
                </div>
                <div className="text-muted-foreground">
                  {node.genome.language} · {node.genome.framing} · {node.genome.mutator}
                </div>
                <div>
                  {STAGES[node.stage]?.label} · blast {node.blast}
                </div>
              </TooltipContent>
            </Tooltip>
          ))}
        </div>
        <div />
        <div className="flex justify-between pt-1 text-[11px] text-muted-foreground tabular-nums">
          <span>1</span>
          <span>query →</span>
          <span>{n}</span>
        </div>
      </div>
    </ChartFrame>
  )
}
