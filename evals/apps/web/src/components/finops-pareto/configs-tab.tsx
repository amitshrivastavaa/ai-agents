"use client"

import { useState } from "react"

import { Badge } from "@/components/ui/badge"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { FpConfigResult, FpSweepView } from "@/lib/api/client"
import { formatEstimate, formatPercent } from "@/lib/format"

import { fmtAcc, fmtCost, fmtCostCI, fmtMs, ReconBadge } from "./primitives"

export function ConfigsTab({ sweep }: { sweep: FpSweepView }) {
  const [open, setOpen] = useState<string>()
  const rows = [...sweep.configs].sort(
    (a, b) => a.estimates.cost_per_task.value - b.estimates.cost_per_task.value,
  )
  const current = sweep.configs.find((c) => c.config.id === open)
  const conf = formatPercent(sweep.confidence)
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">
        Cheapest first. Select a row for its per-stratum accuracy and its cost reconciliation.
      </p>
      <div className="overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Config</TableHead>
              <TableHead>Spec</TableHead>
              <TableHead className="text-right">Accuracy [{conf} CI]</TableHead>
              <TableHead className="text-right">Cost / task</TableHead>
              <TableHead className="text-right">Cost / correct</TableHead>
              <TableHead className="text-right">p50</TableHead>
              <TableHead className="text-right">p95</TableHead>
              <TableHead className="text-right">P(frontier)</TableHead>
              <TableHead className="text-right">Refusals · malformed · errors</TableHead>
              <TableHead>Bill</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((c) => (
              <TableRow
                key={c.config.id}
                className="cursor-pointer"
                tabIndex={0}
                onClick={() => setOpen(c.config.id)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault()
                    setOpen(c.config.id)
                  }
                }}
              >
                <TableCell className="font-medium">
                  <div className="flex items-center gap-2">
                    {c.config.id}
                    {sweep.selection.chosen === c.config.id && <Badge>selected</Badge>}
                    {!c.on_frontier && <Badge variant="outline">dominated</Badge>}
                  </div>
                </TableCell>
                <TableCell className="text-xs text-muted-foreground">
                  <div>{c.spec}</div>
                  <div className="font-mono">{c.version}</div>
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {fmtAcc(c.estimates.accuracy)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {fmtCost(c.estimates.cost_per_task.value)}
                  <div className="text-xs text-muted-foreground">
                    {fmtCostCI(c.estimates.cost_per_task)}
                  </div>
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {fmtCost(c.estimates.cost_per_correct_task?.value)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {fmtMs(c.estimates.latency_p50_ms?.value)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {fmtMs(c.estimates.latency_p95_ms?.value)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatPercent(c.estimates.frontier_probability)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {c.n_refusals} · {c.n_malformed} · {c.estimates.n_errors}
                </TableCell>
                <TableCell>
                  <ReconBadge ok={c.reconciliation.ok} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <ConfigSheet config={current} sweep={sweep} onClose={() => setOpen(undefined)} />
    </div>
  )
}

function ConfigSheet({
  config: c,
  sweep,
  onClose,
}: {
  config: FpConfigResult | undefined
  sweep: FpSweepView
  onClose: () => void
}) {
  return (
    <Sheet open={!!c} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full overflow-y-auto data-[side=right]:sm:max-w-2xl">
        {c && (
          <>
            <SheetHeader>
              <SheetTitle>{c.config.label}</SheetTitle>
              <SheetDescription>
                {c.spec} · <span className="font-mono">{c.version}</span> · max_tokens{" "}
                {c.config.max_tokens.toLocaleString()}
              </SheetDescription>
            </SheetHeader>
            <div className="space-y-6 px-4 pb-6">
              <section className="space-y-2">
                <h3 className="text-sm font-medium">Cost reconciliation</h3>
                <p className="text-sm text-muted-foreground">
                  The run&apos;s bill computed three independent ways. They must agree to the
                  nano-dollar for the frontier to be trusted.
                </p>
                <Table>
                  <TableBody>
                    <TableRow>
                      <TableCell>Provider-reported, summed per case</TableCell>
                      <TableCell className="text-right tabular-nums">
                        ${c.reconciliation.reported_usd.toFixed(6)}
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell>Price book × tokens, recomputed per case</TableCell>
                      <TableCell className="text-right tabular-nums">
                        ${c.reconciliation.recomputed_usd.toFixed(6)}
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell>Runner usage total</TableCell>
                      <TableCell className="text-right tabular-nums">
                        ${c.reconciliation.run_total_usd.toFixed(6)}
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell>Largest per-case difference</TableCell>
                      <TableCell className="text-right tabular-nums">
                        ${c.reconciliation.max_case_abs_diff_usd.toExponential(1)}
                      </TableCell>
                    </TableRow>
                  </TableBody>
                </Table>
                <div className="flex flex-wrap items-center gap-3 text-sm">
                  <ReconBadge ok={c.reconciliation.ok} />
                  <span className="text-muted-foreground">
                    Price: ${c.reconciliation.price.input}/Mtok in · $
                    {c.reconciliation.price.output}
                    /Mtok out · ${c.reconciliation.price.cache_read}/Mtok cache read
                  </span>
                </div>
                {c.reconciliation.mismatched_cases.length > 0 && (
                  <p className="text-sm text-status-critical">
                    Mismatched: {c.reconciliation.mismatched_cases.join(", ")}
                  </p>
                )}
              </section>
              <section className="space-y-2">
                <h3 className="text-sm font-medium">Accuracy by stratum</h3>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>category / difficulty</TableHead>
                      <TableHead className="text-right">
                        Accuracy [{formatPercent(sweep.confidence)} CI]
                      </TableHead>
                      <TableHead className="text-right">n</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {Object.entries(c.slices).map(([k, e]) => (
                      <TableRow key={k}>
                        <TableCell>{k}</TableCell>
                        <TableCell className="text-right tabular-nums">
                          {formatEstimate(e)}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">{e.n}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </section>
              <p className="text-xs text-muted-foreground">
                Run <span className="font-mono">{c.run_id}</span> · {c.duration_s.toFixed(1)} s
              </p>
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}
