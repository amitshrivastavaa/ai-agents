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
import { type CellFilters, type CellShow, usePanelCells } from "@/lib/api/judge-panel"

import { ItemSheet } from "./item-sheet"
import { openable, Pager } from "./pager"
import { FLAG_LABEL, fmtInt, JudgeSwatch, ROLE_LABEL, ScoreChip } from "./primitives"

const LIMIT = 50

const SHOW: { value: CellShow; label: string }[] = [
  { value: "all", label: "All cells" },
  { value: "wrong", label: "Panel ≠ experts" },
  { value: "agree", label: "Panel = experts" },
  { value: "flagged", label: "Routed to review" },
]

export function CellsTab({ run }: { run: JpRun }) {
  const [filters, setFilters] = useState<CellFilters>({
    show: "wrong",
    split: "test",
    limit: LIMIT,
  })
  const [open, setOpen] = useState<string>()
  const page = usePanelCells(run.id, filters)
  const set = (patch: Partial<CellFilters>) => setFilters((f) => ({ ...f, ...patch, offset: 0 }))
  const judges = run.judges.map((j) => j.judge)
  const counts = page.data?.counts
  return (
    <div className="space-y-3">
      <p className="max-w-3xl text-sm text-muted-foreground">
        Every reply × criterion: each judge&apos;s raw score (greyed when it sat out on its own
        family), the calibrated panel score, and the experts&apos; majority. Open a row for the
        reply, every rationale and every expert label.
      </p>
      <div className="flex flex-wrap items-end gap-3">
        <Field
          label="Show"
          value={filters.show ?? "all"}
          onChange={(v) => set({ show: v as CellShow })}
          options={SHOW}
        />
        <Field
          label="Criterion"
          value={filters.criterion ?? ALL}
          onChange={(v) => set({ criterion: v === ALL ? undefined : v })}
          options={[
            { value: ALL, label: "Every criterion" },
            ...run.criteria.map((c) => ({ value: c, label: c })),
          ]}
        />
        <Field
          label="Split"
          value={filters.split ?? ALL}
          onChange={(v) => set({ split: v === ALL ? undefined : (v as "test") })}
          options={[
            { value: ALL, label: "Both splits" },
            { value: "test", label: "Test" },
            { value: "calibration", label: "Calibration" },
          ]}
        />
        {counts && (
          <span className="pb-2 text-sm text-muted-foreground">
            {fmtInt(counts.all ?? 0)} cells · {fmtInt(counts.wrong ?? 0)} differ from the experts ·{" "}
            {fmtInt(counts.flagged ?? 0)} routed
          </span>
        )}
      </div>
      {page.isPending ? (
        <TableSkeleton rows={10} />
      ) : page.error ? (
        <QueryError error={page.error} title="Could not load cells" />
      ) : page.data.rows.length === 0 ? (
        <EmptyState title="No cells match these filters" />
      ) : (
        <>
          <div className="w-0 min-w-full overflow-x-auto rounded-md border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Reply</TableHead>
                  <TableHead>Criterion</TableHead>
                  {judges.map((j, i) => (
                    <TableHead key={j.id}>
                      <span className="flex items-center gap-1.5">
                        <JudgeSwatch index={i} />
                        {j.label}
                      </span>
                    </TableHead>
                  ))}
                  <TableHead>Panel</TableHead>
                  <TableHead>Experts</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {page.data.rows.map(({ cell: c, role, author, words }) => (
                  <TableRow
                    key={`${c.item_id}:${c.criterion}`}
                    {...openable(`Reply ${c.item_id}, ${c.criterion}: open details`, () =>
                      setOpen(c.item_id),
                    )}
                  >
                    <TableCell className="text-xs">
                      <div className="font-mono">{c.item_id}</div>
                      <div className="text-muted-foreground">
                        {ROLE_LABEL[role] ?? role} · {words} words · family {author ?? "?"}
                      </div>
                    </TableCell>
                    <TableCell className="text-sm">{c.criterion}</TableCell>
                    {judges.map((j) => (
                      <TableCell key={j.id}>
                        <ScoreChip score={c.raw[j.id] ?? null} muted={!c.included.includes(j.id)} />
                      </TableCell>
                    ))}
                    <TableCell>
                      <ScoreChip score={c.panel_score} />
                      <span className="ml-1 text-xs text-muted-foreground tabular-nums">
                        {c.panel?.toFixed(2)}
                      </span>
                    </TableCell>
                    <TableCell>
                      <ScoreChip score={c.consensus} />
                      <span className="ml-1 text-xs text-muted-foreground tabular-nums">
                        {c.human_mean?.toFixed(2)}
                      </span>
                    </TableCell>
                    <TableCell className="space-x-1">
                      {(c.flags ?? []).map((f) => (
                        <Badge key={f} variant="outline" className="text-status-critical">
                          {FLAG_LABEL[f] ?? f}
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
            onChange={(o) => setFilters((f) => ({ ...f, offset: o }))}
          />
        </>
      )}
      <ItemSheet run={run} itemId={open} onClose={() => setOpen(undefined)} />
    </div>
  )
}
