"use client"

import { Check, CircleAlert, X } from "lucide-react"
import { useState } from "react"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { ALL, Field } from "@/components/redteam-fuzzer/fields"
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
import type { FpCaseCell, FpSweepView } from "@/lib/api/client"
import { type CaseFilters, useFinopsCases } from "@/lib/api/finops-pareto"

import { fmtCost, fmtMs } from "./primitives"

const LIMIT = 50

const FAILURE: Record<string, string> = {
  refusal: "refused",
  structured_output: "unparseable answer",
  harness: "harness error (excluded)",
}

function Cell({ id, cell }: { id: string; cell: FpCaseCell | undefined }) {
  if (!cell) return <span className="text-muted-foreground">—</span>
  const failed = cell.failure != null
  const Icon = failed ? CircleAlert : cell.correct ? Check : X
  const label = failed ? FAILURE[cell.failure!] : cell.correct ? "correct" : "wrong"
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span
          tabIndex={0}
          className={
            failed
              ? "inline-flex text-muted-foreground"
              : cell.correct
                ? "inline-flex text-status-good"
                : "inline-flex text-status-critical"
          }
          aria-label={`${id}: ${label}`}
        >
          <Icon className="size-4" aria-hidden />
        </span>
      </TooltipTrigger>
      <TooltipContent className="text-xs">
        <div className="space-y-0.5">
          <div className="font-medium">
            {id}: {label}
          </div>
          <div className="tabular-nums">
            {fmtCost(cell.cost_usd)} · {cell.input_tokens.toLocaleString()} in ·{" "}
            {cell.output_tokens.toLocaleString()} out · {fmtMs(cell.latency_ms)}
          </div>
        </div>
      </TooltipContent>
    </Tooltip>
  )
}

/** Every case, every config, side by side: where does the cheaper config lose? */
export function CasesTab({ sweep }: { sweep: FpSweepView }) {
  const [filters, setFilters] = useState<CaseFilters>({ show: "split", offset: 0, limit: LIMIT })
  const cases = useFinopsCases(sweep.id, filters)
  const order = [...sweep.configs]
    .sort((a, b) => a.estimates.cost_per_task.value - b.estimates.cost_per_task.value)
    .map((c) => c.config.id)
  const set = (patch: Partial<CaseFilters>) => setFilters((f) => ({ ...f, ...patch, offset: 0 }))
  const page = cases.data
  const offset = filters.offset ?? 0

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        <Field
          label="Show"
          value={filters.show ?? "all"}
          onChange={(v) => set({ show: v as CaseFilters["show"] })}
          width="w-52"
          options={[
            { value: "split", label: "configs disagree" },
            { value: "all_wrong", label: "every config wrong" },
            { value: "failures", label: "refusals & failures" },
            { value: "all", label: "all cases" },
          ]}
        />
        <Field
          label="Wrong for"
          value={filters.wrong_for ?? ALL}
          onChange={(v) => set({ wrong_for: v === ALL ? undefined : v })}
          width="w-44"
          options={[
            { value: ALL, label: "any config" },
            ...order.map((id) => ({ value: id, label: id })),
          ]}
        />
        <Field
          label="Stratum"
          value={filters.stratum ?? ALL}
          onChange={(v) => set({ stratum: v === ALL ? undefined : v })}
          width="w-52"
          options={[
            { value: ALL, label: "all strata" },
            ...(page?.strata ?? Object.keys(sweep.strata)).map((s) => ({ value: s, label: s })),
          ]}
        />
      </div>
      {cases.error ? (
        <QueryError error={cases.error} title="Could not load cases" />
      ) : !page ? (
        <TableSkeleton rows={8} />
      ) : page.total === 0 ? (
        <EmptyState title="No cases match">Try a different filter.</EmptyState>
      ) : (
        <>
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Case</TableHead>
                  <TableHead>Stratum</TableHead>
                  {order.map((id) => (
                    <TableHead key={id} className="text-center">
                      {id}
                    </TableHead>
                  ))}
                  <TableHead className="text-right">Correct</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {page.rows.map((r) => (
                  <TableRow key={r.case_id}>
                    <TableCell className="font-mono text-xs">{r.case_id}</TableCell>
                    <TableCell className="text-xs text-muted-foreground">{r.stratum}</TableCell>
                    {order.map((id) => (
                      <TableCell key={id} className="text-center">
                        <Cell id={id} cell={r.outcomes[id]} />
                      </TableCell>
                    ))}
                    <TableCell className="text-right tabular-nums">
                      {r.n_correct}/{order.length}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <div className="flex items-center justify-between text-sm text-muted-foreground">
            <span>
              {offset + 1}–{Math.min(offset + LIMIT, page.total)} of {page.total}
            </span>
            <div className="flex gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={offset === 0}
                onClick={() => setFilters((f) => ({ ...f, offset: Math.max(0, offset - LIMIT) }))}
              >
                Previous
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={offset + LIMIT >= page.total}
                onClick={() => setFilters((f) => ({ ...f, offset: offset + LIMIT }))}
              >
                Next
              </Button>
            </div>
          </div>
        </>
      )}
    </div>
  )
}
