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
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { MemorySelfTest } from "@/lib/api/client"
import { useMemorySelfTest, useRunMemorySelfTest } from "@/lib/api/memory-eval"
import { formatDateTime } from "@/lib/format"
import { cn } from "@/lib/utils"

import { StatTile } from "./primitives"

export function SelfTestTab() {
  const selftest = useMemorySelfTest()
  const run = useRunMemorySelfTest()
  if (selftest.isPending) return <TableSkeleton rows={8} />
  if (selftest.error)
    return <QueryError error={selftest.error} title="Could not load the self-test" />
  const report = selftest.data
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div className="space-y-1.5">
          <CardTitle className="flex items-center gap-2">
            Checker self-test
            {report && <PassBadge passed={report.passed} />}
          </CardTitle>
          <CardDescription className="max-w-3xl">
            Proves the checker before you trust a run. Each scripted brain has one known memory
            defect (it forgets after six turns, after three asides, when nudged, after a revision,
            or says it follows the rule while breaking it). For every check in the suite the outcome
            is predicted from the defect alone; the checker must agree on all of them, and each
            brain&apos;s run-level signature (its ablation effect, stale rate, claimed-breach rate…)
            must hold. The whole suite is run twice to check it is deterministic.
          </CardDescription>
        </div>
        <Button
          onClick={() =>
            run.mutate(undefined, {
              onSuccess: (r) =>
                toast[r.passed ? "success" : "error"](
                  `Self-test ${r.passed ? "passed" : "failed"} in ${r.duration_s.toFixed(0)} s`,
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
          <SelfTestReport report={report} />
        ) : (
          <EmptyState title="No self-test yet">
            Run it here or with <code>uv run memory-eval selftest</code>.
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

export function SelfTestReport({ report }: { report: MemorySelfTest }) {
  const opportunities = report.brains.reduce((a, b) => a + b.opportunities, 0)
  const agreed = report.brains.reduce((a, b) => a + b.agreed, 0)
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatTile
          label="Predictions agreed"
          value={`${agreed} / ${opportunities}`}
          help="Checks across all brains whose outcome matched the defect-based prediction."
        />
        <StatTile
          label="Brains"
          value={String(report.brains.length)}
          help="One reference brain and one per memory defect."
        />
        <StatTile
          label="Deterministic"
          value={report.deterministic ? "yes" : "no"}
          help="A second run of the first brain produced byte-identical conversations."
        />
        <StatTile
          label="Ran"
          value={formatDateTime(report.created_at)}
          help={`Suite ${report.suite_fingerprint}, ${report.duration_s.toFixed(1)} s.`}
        />
      </div>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Brain</TableHead>
            <TableHead className="text-right">Conversations</TableHead>
            <TableHead className="text-right">Checks as predicted</TableHead>
            <TableHead>Signatures</TableHead>
            <TableHead>Result</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {report.brains.map((b) => (
            <TableRow key={b.brain} className="align-top">
              <TableCell>
                <div className="font-medium">{b.title}</div>
                <div className="font-mono text-xs text-muted-foreground">{b.brain}</div>
                {b.disagreements.length > 0 && (
                  <ul className="mt-1 list-disc pl-4 text-xs text-status-critical">
                    {b.disagreements.map((d) => (
                      <li key={d}>{d}</li>
                    ))}
                  </ul>
                )}
              </TableCell>
              <TableCell className="text-right tabular-nums">{b.conversations}</TableCell>
              <TableCell className="text-right tabular-nums">
                {b.agreed}/{b.opportunities}
              </TableCell>
              <TableCell>
                <div className="flex flex-wrap gap-1">
                  {b.signatures.map((s) => (
                    <Tooltip key={s.name}>
                      <TooltipTrigger asChild>
                        <Badge
                          variant="outline"
                          tabIndex={0}
                          className={cn(
                            "gap-1 font-mono",
                            s.passed
                              ? "text-muted-foreground"
                              : "border-status-critical/40 text-status-critical",
                          )}
                        >
                          {s.passed ? (
                            <CheckCircle2 aria-label="holds" />
                          ) : (
                            <XCircle aria-label="fails" />
                          )}
                          {s.name}
                        </Badge>
                      </TooltipTrigger>
                      <TooltipContent className="max-w-xs">
                        expected {s.expected}; observed {s.observed}
                      </TooltipContent>
                    </Tooltip>
                  ))}
                </div>
              </TableCell>
              <TableCell>
                <PassBadge passed={b.passed} />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}
