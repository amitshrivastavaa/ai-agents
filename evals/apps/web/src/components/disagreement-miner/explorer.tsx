"use client"

import { ChevronLeft, ChevronRight, Download } from "lucide-react"
import { useMemo, useState } from "react"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Field } from "@/components/redteam-fuzzer/fields"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { DmOverview, DmRow, DmStudyOut } from "@/lib/api/client"
import { type DisagreementFilters, useMinerDisagreements } from "@/lib/api/disagreement-miner"

import { ItemSheet } from "./item-sheet"
import { KindBadge, ScoreChip } from "./primitives"

const PAGE = 25
const ALL = "all"

export function Explorer({ study, overview }: { study: DmStudyOut; overview: DmOverview }) {
  const [criterion, setCriterion] = useState(ALL)
  const [split, setSplit] = useState(ALL)
  const [change, setChange] = useState<NonNullable<DisagreementFilters["change"]>>("all")
  const [cluster, setCluster] = useState(ALL)
  const [q, setQ] = useState("")
  const [offset, setOffset] = useState(0)
  const [picked, setPicked] = useState<DmRow>()

  const clusters = useMemo(
    () => study.rounds.flatMap((r) => r.clusters.map((c) => c.id)),
    [study.rounds],
  )
  const filters: DisagreementFilters = {
    criterion: criterion === ALL ? undefined : criterion,
    split: split === ALL ? undefined : (split as DisagreementFilters["split"]),
    change,
    cluster: cluster === ALL ? undefined : cluster,
    q: q.trim() || undefined,
    offset,
    limit: PAGE,
  }
  const rows = useMinerDisagreements(study.id, filters)
  const reset =
    <T,>(set: (v: T) => void) =>
    (v: T) => {
      set(v)
      setOffset(0)
    }
  const total = rows.data?.total ?? 0

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div className="space-y-1.5">
          <CardTitle>Disagreement explorer</CardTitle>
          <CardDescription className="max-w-3xl">
            Every item × criterion where the judge and the experts&apos; consensus differ under v1
            or under the final rubric, or where the experts split, most severe first (distance × the
            annotators&apos; confidence). Open a row to see each annotator&apos;s reasoning beside
            the judge&apos;s under both rubrics, and the exact prompt each rubric produces.
          </CardDescription>
        </div>
        <Button variant="outline" size="sm" asChild>
          <a href={`/api/v1/disagreement-miner/studies/${study.id}/export.csv`}>
            <Download />
            CSV
          </a>
        </Button>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-end gap-3">
          <Field
            label="Criterion"
            value={criterion}
            onChange={reset(setCriterion)}
            width="w-40"
            options={[
              { value: ALL, label: "All criteria" },
              ...overview.criteria.map((c) => ({ value: c.id, label: c.title })),
            ]}
          />
          <Field
            label="Change"
            value={change}
            onChange={reset((v: string) => setChange(v as typeof change))}
            width="w-48"
            options={[
              { value: "all", label: "Everything" },
              { value: "fixed", label: "Fixed by the final rubric" },
              { value: "remaining", label: "Still disagree" },
              { value: "introduced", label: "Introduced by a revision" },
              { value: "split", label: "Experts split" },
            ]}
          />
          <Field
            label="Split"
            value={split}
            onChange={reset(setSplit)}
            width="w-32"
            options={[
              { value: ALL, label: "All splits" },
              { value: "mining", label: "Mining" },
              { value: "validation", label: "Validation" },
              { value: "test", label: "Test" },
            ]}
          />
          <Field
            label="Cluster (round 1)"
            value={cluster}
            onChange={reset(setCluster)}
            width="w-60"
            options={[
              { value: ALL, label: "Any cluster" },
              ...clusters.map((c) => ({ value: c, label: c })),
            ]}
          />
          <label className="space-y-1">
            <span className="block text-xs text-muted-foreground">Search</span>
            <Input
              className="w-56"
              value={q}
              onChange={(e) => {
                setQ(e.target.value)
                setOffset(0)
              }}
              placeholder="item id or rationale text"
              aria-label="Search"
            />
          </label>
        </div>
        {rows.isPending ? (
          <TableSkeleton rows={8} />
        ) : rows.error ? (
          <QueryError error={rows.error} title="Could not load disagreements" />
        ) : rows.data.rows.length === 0 ? (
          <EmptyState title="Nothing matches">Loosen the filters above.</EmptyState>
        ) : (
          <>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Item</TableHead>
                  <TableHead>Criterion</TableHead>
                  <TableHead>Split</TableHead>
                  <TableHead>Experts</TableHead>
                  <TableHead>Consensus</TableHead>
                  <TableHead>v1</TableHead>
                  <TableHead>Final</TableHead>
                  <TableHead>Now</TableHead>
                  <TableHead>Why the judge said so (v1)</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.data.rows.map((r) => (
                  <TableRow
                    key={`${r.item_id}-${r.criterion}`}
                    className="cursor-pointer align-top"
                    onClick={() => setPicked(r)}
                    onKeyDown={(e) => e.key === "Enter" && setPicked(r)}
                    tabIndex={0}
                  >
                    <TableCell className="font-mono text-xs">{r.item_id}</TableCell>
                    <TableCell className="text-xs">{r.criterion}</TableCell>
                    <TableCell className="text-xs">{r.split}</TableCell>
                    <TableCell className="font-mono text-xs tabular-nums">
                      {r.human.join(" ")}
                    </TableCell>
                    <TableCell>
                      <ScoreChip score={r.consensus} />
                    </TableCell>
                    <TableCell>
                      <ScoreChip score={r.v1_score} muted={r.v1_kind === "agree"} />
                    </TableCell>
                    <TableCell>
                      <ScoreChip score={r.final_score} muted={r.final_kind === "agree"} />
                    </TableCell>
                    <TableCell>
                      <KindBadge kind={r.final_kind} />
                    </TableCell>
                    <TableCell className="max-w-md text-xs whitespace-normal text-muted-foreground">
                      {r.v1_rationale}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <div className="flex items-center justify-between text-sm text-muted-foreground">
              <span>
                {offset + 1}–{Math.min(offset + PAGE, total)} of {total}
              </span>
              <div className="flex gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={offset === 0}
                  onClick={() => setOffset(Math.max(0, offset - PAGE))}
                >
                  <ChevronLeft />
                  Previous
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={offset + PAGE >= total}
                  onClick={() => setOffset(offset + PAGE)}
                >
                  Next
                  <ChevronRight />
                </Button>
              </div>
            </div>
          </>
        )}
      </CardContent>
      <ItemSheet
        study={study}
        overview={overview}
        row={picked}
        onOpenChange={(open) => !open && setPicked(undefined)}
      />
    </Card>
  )
}
