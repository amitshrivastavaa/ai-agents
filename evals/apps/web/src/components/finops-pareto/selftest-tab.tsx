"use client"

import { Loader2, Play } from "lucide-react"
import { toast } from "sonner"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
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
import { useFinopsSelfTest, useRunFinopsSelfTest } from "@/lib/api/finops-pareto"
import { formatDateTime } from "@/lib/format"

import { PassBadge } from "./primitives"

const show = (v: unknown) =>
  v == null ? "—" : typeof v === "string" ? v : JSON.stringify(v).replace(/,/g, ", ")

export function SelfTestTab() {
  const selftest = useFinopsSelfTest()
  const run = useRunFinopsSelfTest()
  if (selftest.isPending) return <TableSkeleton rows={8} />
  if (selftest.error)
    return <QueryError error={selftest.error} title="Could not load the self-test" />
  const report = selftest.data
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div className="space-y-1.5">
          <CardTitle className="flex items-center gap-2">
            Planted-truth self-test {report && <PassBadge passed={report.passed} />}
          </CardTitle>
          <CardDescription className="max-w-3xl">
            Five planted configs answer an exactly known number of cases with fixed token counts, so
            every cost, interval and choice has a hand-computable answer. One of them scores 96% on
            200 cases: above a 95% target on the point estimate, below it on the lower bound. The
            selector must refuse it. The test also checks that mis-billing fails reconciliation,
            harness errors are excluded, the live spend cap holds, intervals cover planted truth,
            and reruns are identical. It does not use the simulation.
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
          {run.isPending ? "Running (≈20 s)…" : report ? "Re-run" : "Run self-test"}
        </Button>
      </CardHeader>
      <CardContent>
        {report ? (
          <div className="space-y-2">
            <p className="text-sm text-muted-foreground">
              {report.checks.filter((c) => c.passed).length}/{report.checks.length} checks passed ·{" "}
              {report.created_at ? formatDateTime(report.created_at) : "—"} ·{" "}
              {report.duration_s.toFixed(1)} s
            </p>
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Check</TableHead>
                    <TableHead>What it verifies</TableHead>
                    <TableHead>Observed</TableHead>
                    <TableHead />
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {report.checks.map((c) => (
                    <TableRow key={c.name}>
                      <TableCell className="font-mono text-xs">{c.name}</TableCell>
                      <TableCell className="max-w-md text-sm whitespace-normal">
                        {c.detail}
                      </TableCell>
                      <TableCell className="max-w-xs font-mono text-xs break-words whitespace-normal">
                        {show(c.observed)}
                      </TableCell>
                      <TableCell>
                        <PassBadge passed={c.passed} />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </div>
        ) : (
          <EmptyState title="No self-test yet">
            Run it here or with <code>uv run finops-pareto selftest --save</code>.
          </EmptyState>
        )}
      </CardContent>
    </Card>
  )
}
