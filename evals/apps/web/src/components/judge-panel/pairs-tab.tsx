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
import { type PairFilters, type PairShow, usePanelPairs } from "@/lib/api/judge-panel"
import { cn } from "@/lib/utils"

import { ItemSheet } from "./item-sheet"
import { openable, Pager } from "./pager"
import { ABSTAIN_LABEL, JudgeSwatch } from "./primitives"

const LIMIT = 50

const SHOW: { value: PairShow; label: string }[] = [
  { value: "all", label: "All pairs" },
  { value: "wrong", label: "Panel ≠ experts" },
  { value: "inconsistent", label: "A judge flipped with the order" },
  { value: "disagreement", label: "Judges picked opposite replies" },
]

function Verdict({ v }: { v: "A" | "B" | "tie" | null | undefined }) {
  return <span className="font-mono text-xs">{v ?? "—"}</span>
}

export function PairsTab({ run }: { run: JpRun }) {
  const [filters, setFilters] = useState<PairFilters>({ show: "all", limit: LIMIT })
  const [open, setOpen] = useState<string>()
  const page = usePanelPairs(run.id, filters)
  const set = (patch: Partial<PairFilters>) => setFilters((f) => ({ ...f, ...patch, offset: 0 }))
  const judges = run.judges.map((j) => j.judge)
  if (!run.pairwise) return <EmptyState title="Pairwise judging was off for this run" />
  return (
    <div className="space-y-3">
      <p className="max-w-3xl text-sm text-muted-foreground">
        Every pair was shown to every judge twice, A first then B first. Each cell reads{" "}
        <span className="font-mono">AB · BA ⇒ verdict</span>; an answer that changes with the order
        is a tie. Quality pairs are two replies to the same request; verbosity probes are a reply
        and the same reply padded with filler.
      </p>
      <div className="flex flex-wrap items-end gap-3">
        <Field
          label="Show"
          value={filters.show ?? "all"}
          onChange={(v) => set({ show: v as PairShow })}
          width="w-64"
          options={SHOW}
        />
        <Field
          label="Kind"
          value={filters.kind ?? ALL}
          onChange={(v) => set({ kind: v === ALL ? undefined : (v as "quality") })}
          options={[
            { value: ALL, label: "Both kinds" },
            { value: "quality", label: "Quality pairs" },
            { value: "verbosity", label: "Verbosity probes" },
          ]}
        />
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
                  <TableHead>Pair</TableHead>
                  <TableHead className="text-right">Words A / B</TableHead>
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
                </TableRow>
              </TableHeader>
              <TableBody>
                {page.data.rows.map((p) => (
                  <TableRow
                    key={p.pair_id}
                    {...openable(`Pair ${p.pair_id}: open reply A`, () => setOpen(p.a))}
                  >
                    <TableCell className="text-xs">
                      <div className="font-mono">{p.pair_id}</div>
                      <div className="text-muted-foreground">
                        {p.kind === "verbosity" ? "verbosity probe" : "quality pair"} · {p.split}
                      </div>
                    </TableCell>
                    <TableCell className="text-right text-xs tabular-nums">
                      {p.a_words} / {p.b_words}
                    </TableCell>
                    {judges.map((j) => {
                      const v = p.judges.find((x) => x.judge === j.id)
                      return (
                        <TableCell key={j.id} className="whitespace-nowrap">
                          {v ? (
                            <span className={cn(v.abstained && "opacity-50")}>
                              <Verdict v={v.ab} /> · <Verdict v={v.ba} /> ⇒{" "}
                              <span className="font-medium">
                                <Verdict v={v.verdict} />
                              </span>
                              {!v.consistent && (
                                <span className="ml-1 text-xs text-status-critical">flip</span>
                              )}
                              {v.abstained && (
                                <span className="ml-1 text-xs text-muted-foreground">
                                  ({ABSTAIN_LABEL[v.abstained] ?? v.abstained})
                                </span>
                              )}
                            </span>
                          ) : (
                            "—"
                          )}
                        </TableCell>
                      )
                    })}
                    <TableCell>
                      <Badge
                        variant="outline"
                        className={cn(p.panel !== p.human && "text-status-critical")}
                      >
                        {p.panel}
                      </Badge>
                    </TableCell>
                    <TableCell>
                      <Badge variant="outline">{p.human}</Badge>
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
