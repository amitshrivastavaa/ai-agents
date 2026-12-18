"use client"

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
import type { ShExperiment, ShPairRecord } from "@/lib/api/client"
import { type PairFilters, type PairOutcomeFilter, useShadowPairs } from "@/lib/api/shadow-eval"

import { PairSheet } from "./pair-sheet"
import { fmtInt, fmtMs, OUTCOME_LABEL, OutcomeBadge, PassMark } from "./primitives"

const LIMIT = 50

const OUTCOMES: { value: PairOutcomeFilter; label: string }[] = [
  { value: "all", label: "All pairs" },
  { value: "disagree", label: "Arms disagree" },
  { value: "loss", label: OUTCOME_LABEL.loss },
  { value: "win", label: OUTCOME_LABEL.win },
  { value: "tie", label: OUTCOME_LABEL.tie },
  { value: "ungradeable", label: OUTCOME_LABEL.ungradeable },
]

const JUDGED = [
  { value: ALL, label: "Judged or not" },
  { value: "yes", label: "Judged" },
  { value: "no", label: "Not judged" },
]

const JUDGE_LABEL = { prod: "production", shadow: "shadow", tie: "tie" } as const

export function PairsTab({ exp }: { exp: ShExperiment }) {
  const [filters, setFilters] = useState<PairFilters>({ outcome: "disagree", limit: LIMIT })
  const [open, setOpen] = useState<ShPairRecord>()
  const page = useShadowPairs(exp.id, filters)
  const set = (patch: Partial<PairFilters>) => setFilters((f) => ({ ...f, ...patch, offset: 0 }))
  const offset = filters.offset ?? 0
  const failures = page.data?.failures ?? {}

  return (
    <div className="space-y-3">
      <p className="max-w-3xl text-sm text-muted-foreground">
        Every mirrored request, with both arms graded against the cart state they produced. Requests
        are stored without personal data: user and session are keyed pseudonyms and free text is
        scrubbed. Trajectories are kept for up to {exp.spec.keep_examples} disagreements.
      </p>
      <div className="flex flex-wrap items-end gap-3">
        <Field
          label="Outcome"
          value={filters.outcome ?? "all"}
          onChange={(v) => set({ outcome: v as PairOutcomeFilter })}
          options={OUTCOMES}
        />
        <Field
          label="Shadow check failed"
          value={filters.failure ?? ALL}
          onChange={(v) => set({ failure: v === ALL ? undefined : v })}
          width="w-56"
          options={[
            { value: ALL, label: "Any check" },
            ...Object.entries(failures).map(([k, n]) => ({
              value: k,
              label: `${k} (${fmtInt(n)})`,
            })),
          ]}
        />
        <Field
          label="Judge"
          value={filters.judged == null ? ALL : filters.judged ? "yes" : "no"}
          onChange={(v) => set({ judged: v === ALL ? undefined : v === "yes" })}
          options={JUDGED}
        />
        {page.data && (
          <span className="pb-2 text-sm text-muted-foreground">
            {fmtInt(page.data.total)} pairs · shadow better {fmtInt(page.data.counts.win ?? 0)} ·
            worse {fmtInt(page.data.counts.loss ?? 0)}
          </span>
        )}
      </div>

      {page.isPending ? (
        <TableSkeleton rows={10} />
      ) : page.error ? (
        <QueryError error={page.error} title="Could not load pairs" />
      ) : page.data.rows.length === 0 ? (
        <EmptyState title="No pairs match these filters" />
      ) : (
        <>
          <div className="w-0 min-w-full overflow-x-auto rounded-md border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="text-right">#</TableHead>
                  <TableHead>Request</TableHead>
                  <TableHead>Outcome</TableHead>
                  <TableHead>Production</TableHead>
                  <TableHead>Shadow</TableHead>
                  <TableHead>Shadow failed</TableHead>
                  <TableHead>Judge</TableHead>
                  <TableHead className="text-right">Latency prod / shadow</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {page.data.rows.map((p) => (
                  <TableRow
                    key={p.index}
                    className="cursor-pointer"
                    onClick={() => setOpen(p)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault()
                        setOpen(p)
                      }
                    }}
                    tabIndex={0}
                    aria-label={`Pair ${p.index}: ${OUTCOME_LABEL[p.outcome]}. Open details`}
                  >
                    <TableCell className="text-right text-xs text-muted-foreground tabular-nums">
                      {fmtInt(p.index)}
                    </TableCell>
                    <TableCell className="text-sm">
                      <div className="max-w-[22rem] truncate" title={p.request.text}>
                        {p.request.text}
                      </div>
                    </TableCell>
                    <TableCell>
                      <OutcomeBadge outcome={p.outcome} />
                    </TableCell>
                    <TableCell>
                      <PassMark passed={p.prod.passed} />
                    </TableCell>
                    <TableCell>
                      <PassMark passed={p.shadow.passed} />
                    </TableCell>
                    <TableCell className="font-mono text-xs">
                      {p.shadow.failures.join(", ") || "—"}
                    </TableCell>
                    <TableCell className="text-xs">
                      {p.judge ? JUDGE_LABEL[p.judge.preferred] : "—"}
                    </TableCell>
                    <TableCell className="text-right text-xs tabular-nums">
                      {fmtMs(p.prod.latency_ms)} / {fmtMs(p.shadow.latency_ms)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <div className="flex items-center justify-between text-sm">
            <span className="text-muted-foreground">
              {fmtInt(offset + 1)}–{fmtInt(Math.min(offset + LIMIT, page.data.total))} of{" "}
              {fmtInt(page.data.total)}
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
                disabled={offset + LIMIT >= page.data.total}
                onClick={() => setFilters((f) => ({ ...f, offset: offset + LIMIT }))}
              >
                Next
              </Button>
            </div>
          </div>
        </>
      )}
      <PairSheet experimentId={exp.id} pair={open} onClose={() => setOpen(undefined)} />
    </div>
  )
}
