"use client"

import { Loader2, Play } from "lucide-react"
import { toast } from "sonner"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { StatTile } from "@/components/chaos-harness/primitives"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { DmOverview, DmSelfTest } from "@/lib/api/client"
import { useMinerSelfTest, useRunMinerSelfTest } from "@/lib/api/disagreement-miner"
import { formatDateTime } from "@/lib/format"
import { cn } from "@/lib/utils"

import { PassBadge } from "./primitives"

export function SelfTestTab({ overview }: { overview: DmOverview }) {
  const selftest = useMinerSelfTest()
  const run = useRunMinerSelfTest()
  if (selftest.isPending) return <TableSkeleton rows={8} />
  if (selftest.error)
    return <QueryError error={selftest.error} title="Could not load the self-test" />
  const report = selftest.data
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
          <div className="space-y-1.5">
            <CardTitle className="flex items-center gap-2">
              Miner self-test
              {report && <PassBadge passed={report.passed} />}
            </CardTitle>
            <CardDescription className="max-w-3xl">
              The synthetic set has known gaps between rubric v1 and the experts, and one criterion
              on which the experts themselves split. The miner is never told about either. This
              checks that it finds each gap in one cluster, routes the split to people, fixes the
              gaps on held-out items with a lift whose interval excludes zero, rejects harmful and
              noise edits, never leaks test items into fitting, repeats exactly, flags the careless
              annotator and round-trips every import format.
            </CardDescription>
          </div>
          <Button
            onClick={() =>
              run.mutate(undefined, {
                onSuccess: (r) =>
                  toast[r.passed ? "success" : "error"](
                    `Self-test ${r.passed ? "passed" : "failed"}`,
                  ),
                onError: (e) => toast.error(e.message),
              })
            }
            disabled={run.isPending}
          >
            {run.isPending ? <Loader2 className="animate-spin" /> : <Play />}
            {run.isPending ? "Running (≈15 s)…" : report ? "Re-run" : "Run self-test"}
          </Button>
        </CardHeader>
        <CardContent>
          {report ? (
            <SelfTestReport report={report} />
          ) : (
            <EmptyState title="No self-test yet">
              Run it here or with <code>uv run disagreement-miner selftest</code>.
            </EmptyState>
          )}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>What was planted</CardTitle>
          <CardDescription>
            Read only by the self-test. The miner and the drafter never see this list.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Gap</TableHead>
                <TableHead>Criterion</TableHead>
                <TableHead>Direction</TableHead>
                <TableHead>What v1 gets wrong</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {overview.planted_gaps.map((g) => (
                <TableRow key={g.id}>
                  <TableCell className="font-mono text-xs">{g.id}</TableCell>
                  <TableCell>{g.criterion}</TableCell>
                  <TableCell className="text-xs">
                    {g.direction === "judge_lenient" ? "judge too lenient" : "judge too strict"}
                  </TableCell>
                  <TableCell className="text-sm whitespace-normal">{g.about}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  )
}

export function SelfTestReport({ report }: { report: DmSelfTest }) {
  const passed = report.checks.filter((c) => c.passed).length
  const total = report.checks.reduce((s, c) => s + c.seconds, 0)
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-3">
        <StatTile
          label="Checks passed"
          value={`${passed} / ${report.checks.length}`}
          help="Each check compares what the miner did with what was planted."
        />
        <StatTile
          label="Synthetic items"
          value={String(report.items ?? "–")}
          help={`Seed ${report.seed}, ${total.toFixed(1)} s in all.`}
        />
        <StatTile
          label="Ran"
          value={report.created_at ? formatDateTime(report.created_at) : "–"}
          help="When this report was saved."
        />
      </div>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Check</TableHead>
            <TableHead>Catches</TableHead>
            <TableHead>Observed</TableHead>
            <TableHead className="text-right">Took</TableHead>
            <TableHead>Result</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {report.checks.map((c) => (
            <TableRow key={c.name} className="align-top">
              <TableCell className="font-medium whitespace-normal">{c.name}</TableCell>
              <TableCell className="max-w-64 text-xs whitespace-normal text-muted-foreground">
                {c.catches}
              </TableCell>
              <TableCell
                className={cn(
                  "max-w-xl text-xs whitespace-normal",
                  !c.passed && "text-status-critical",
                )}
              >
                {c.detail}
              </TableCell>
              <TableCell className="text-right text-xs tabular-nums">
                {c.seconds.toFixed(1)} s
              </TableCell>
              <TableCell>
                <PassBadge passed={c.passed} />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}
