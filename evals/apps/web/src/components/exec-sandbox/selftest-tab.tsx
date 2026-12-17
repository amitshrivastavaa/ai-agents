"use client"

import { CheckCircle2, Loader2, Play, XCircle } from "lucide-react"
import { toast } from "sonner"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Badge } from "@/components/ui/badge"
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
import type { EsSelfTest } from "@/lib/api/client"
import { useExecSelfTest, useRunExecSelfTest } from "@/lib/api/exec-sandbox"
import { formatDateTime } from "@/lib/format"
import { cn } from "@/lib/utils"

import { StatTile } from "./primitives"

export function SelfTestTab() {
  const selftest = useExecSelfTest()
  const run = useRunExecSelfTest()
  if (selftest.isPending) return <TableSkeleton rows={8} />
  if (selftest.error)
    return <QueryError error={selftest.error} title="Could not load the self-test" />
  const report = selftest.data
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div className="space-y-1.5">
          <CardTitle className="flex items-center gap-2">
            Sandbox self-test
            {report && <PassBadge passed={report.passed} />}
          </CardTitle>
          <CardDescription className="max-w-3xl">
            Proves the sandbox and the grader before you trust an accuracy. The kernel must hold
            every escape with the guard off; every labelled candidate must get its label; hidden
            variants must catch answers that only fit what they saw; execution must beat reading the
            code; a run must give the same verdicts twice and on every backend; and the scripted
            profiles must come out in the order they were written to. The quick version here skips
            the cross-backend and full-pool checks; run the full one with{" "}
            <code>uv run exec-sandbox selftest</code>.
          </CardDescription>
        </div>
        <Button
          onClick={() =>
            run.mutate(
              { quick: true },
              {
                onSuccess: (r) =>
                  toast[r.passed ? "success" : "error"](
                    `Self-test ${r.passed ? "passed" : "failed"}`,
                  ),
                onError: (e) => toast.error(e.message),
              },
            )
          }
          disabled={run.isPending}
        >
          {run.isPending ? <Loader2 className="animate-spin" /> : <Play />}
          {run.isPending ? "Running (≈1 min)…" : report ? "Re-run (quick)" : "Run quick self-test"}
        </Button>
      </CardHeader>
      <CardContent>
        {report ? (
          <SelfTestReport report={report} />
        ) : (
          <EmptyState title="No self-test yet">
            Run it here or with <code>uv run exec-sandbox selftest</code>.
          </EmptyState>
        )}
      </CardContent>
    </Card>
  )
}

function PassBadge({ passed }: { passed: boolean }) {
  const Icon = passed ? CheckCircle2 : XCircle
  return (
    <Badge
      variant="outline"
      className={cn(
        "gap-1",
        passed
          ? "border-status-good/40 text-status-good"
          : "border-status-critical/40 text-status-critical",
      )}
    >
      <Icon aria-hidden />
      {passed ? "PASS" : "FAIL"}
    </Badge>
  )
}

export function SelfTestReport({ report }: { report: EsSelfTest }) {
  const passed = report.checks.filter((c) => c.passed).length
  const total = report.checks.reduce((s, c) => s + c.seconds, 0)
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatTile
          label="Checks passed"
          value={`${passed} / ${report.checks.length}`}
          help="Each check runs real code in the sandbox and compares the outcome with what it must be."
        />
        <StatTile
          label="Primary backend"
          value={report.primary || "–"}
          help={Object.entries(report.backends ?? {})
            .map(([k, v]) => `${k}: ${v}`)
            .join(" · ")}
        />
        <StatTile
          label="Mode"
          value={report.quick ? "quick" : "full"}
          help={`Seed ${report.seed}, ${total.toFixed(0)} s in all.`}
        />
        <StatTile
          label="Ran"
          value={formatDateTime(report.created_at)}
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
              <TableCell className="font-medium">{c.name}</TableCell>
              <TableCell className="max-w-72 text-xs whitespace-normal text-muted-foreground">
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
