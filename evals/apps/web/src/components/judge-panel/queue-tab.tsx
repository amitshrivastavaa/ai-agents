"use client"

import { useState } from "react"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { ALL, Field } from "@/components/redteam-fuzzer/fields"
import { Badge } from "@/components/ui/badge"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { JpRun } from "@/lib/api/client"
import { type QueueFilters, usePanelQueue } from "@/lib/api/judge-panel"

import { ItemSheet } from "./item-sheet"
import { openable, Pager } from "./pager"
import { FLAG_LABEL, fmtInt, fmtPct, JudgeSwatch, ScoreChip } from "./primitives"

const LIMIT = 25

export function QueueTab({ run }: { run: JpRun }) {
  const [filters, setFilters] = useState<QueueFilters>({ limit: LIMIT })
  const [open, setOpen] = useState<string>()
  const page = usePanelQueue(run.id, filters)
  const q = run.queue
  const judges = run.judges.map((j) => j.judge)
  return (
    <div className="space-y-3">
      <p className="max-w-3xl text-sm text-muted-foreground">
        Replies the panel should not decide alone: on at least one criterion the calibrated judges
        differ by {q.threshold} or more, or fewer than two judges could score it. On the test split
        the panel is wrong on {fmtPct(q.error_rate_queued)} of queued cells against{" "}
        {fmtPct(q.error_rate_rest)} elsewhere, so a reviewer&apos;s time goes where the errors are.
        Sorted by the widest disagreement.
      </p>
      <div className="flex flex-wrap items-end gap-3">
        <Field
          label="Split"
          value={filters.split ?? ALL}
          onChange={(v) =>
            setFilters({ ...filters, offset: 0, split: v === ALL ? undefined : (v as "test") })
          }
          options={[
            { value: ALL, label: "Both splits" },
            { value: "test", label: "Test" },
            { value: "calibration", label: "Calibration" },
          ]}
        />
        <span className="pb-2 text-sm text-muted-foreground">
          {fmtInt(q.queued_items)} replies · {fmtInt(q.queued_cells)} cells
        </span>
      </div>
      {page.isPending ? (
        <TableSkeleton rows={8} />
      ) : page.error ? (
        <QueryError error={page.error} title="Could not load the review queue" />
      ) : page.data.rows.length === 0 ? (
        <EmptyState title="Nothing to review">The judges agree on every cell.</EmptyState>
      ) : (
        <>
          <div className="w-0 min-w-full overflow-x-auto rounded-md border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Reply</TableHead>
                  <TableHead>Criteria</TableHead>
                  {judges.map((j, i) => (
                    <TableHead key={j.id}>
                      <span className="flex items-center gap-1.5">
                        <JudgeSwatch index={i} />
                        {j.label}
                      </span>
                    </TableHead>
                  ))}
                  <TableHead>Panel</TableHead>
                  <TableHead className="text-right">Spread</TableHead>
                  <TableHead>Why</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {page.data.rows.map((e) => (
                  <TableRow
                    key={e.item_id}
                    {...openable(`Reply ${e.item_id}: open details`, () => setOpen(e.item_id))}
                  >
                    <TableCell className="font-mono text-xs">
                      {e.item_id}
                      <div className="font-sans text-muted-foreground">{e.split}</div>
                    </TableCell>
                    <TableCell className="space-y-1 text-xs">
                      {e.criteria.map((c) => (
                        <div key={c} className="h-6 leading-6">
                          {c}
                        </div>
                      ))}
                    </TableCell>
                    {judges.map((j) => (
                      <TableCell key={j.id} className="space-y-1">
                        {e.criteria.map((c) => (
                          <div key={c} className="h-6">
                            <ScoreChip score={e.judge_scores[c]?.[j.id] ?? null} />
                          </div>
                        ))}
                      </TableCell>
                    ))}
                    <TableCell className="space-y-1">
                      {e.criteria.map((c) => (
                        <div key={c} className="h-6">
                          <ScoreChip score={e.panel_scores[c] ?? null} />
                        </div>
                      ))}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {e.max_spread?.toFixed(2) ?? "—"}
                    </TableCell>
                    <TableCell className="space-x-1">
                      {e.reasons.map((r) => (
                        <Badge key={r} variant="outline">
                          {FLAG_LABEL[r] ?? r}
                        </Badge>
                      ))}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <Pager
            offset={filters.offset ?? 0}
            limit={LIMIT}
            total={page.data.total}
            onChange={(o) => setFilters({ ...filters, offset: o })}
          />
        </>
      )}
      <ItemSheet run={run} itemId={open} onClose={() => setOpen(undefined)} />
    </div>
  )
}
