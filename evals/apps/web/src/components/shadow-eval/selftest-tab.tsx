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
import { formatDateTime } from "@/lib/format"
import { useRunShadowSelfTest, useShadowSelfTest } from "@/lib/api/shadow-eval"

import { fmtInt, PassBadge } from "./primitives"

export function SelfTestTab() {
  const selftest = useShadowSelfTest()
  const run = useRunShadowSelfTest()
  if (selftest.isPending) return <TableSkeleton rows={8} />
  if (selftest.error)
    return <QueryError error={selftest.error} title="Could not load the self-test" />
  const report = selftest.data
  const passed = report ? report.checks.every((c) => c.passed) : false
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div className="space-y-1.5">
          <CardTitle className="flex items-center gap-2">
            Planted-truth self-test {report && <PassBadge passed={passed} />}
          </CardTitle>
          <CardDescription className="max-w-3xl">
            Every promise of the pipeline, checked against versions whose behaviour is known: the
            router hits its rate and is sticky; no personal value is stored; the shadow never writes
            to production, and a deliberately leaky shadow is caught; the grader never fails a
            fault-free run; A/A stays quiet; a 3-point regression is blocked; a better candidate is
            not flagged; latency and error guardrails fire; the betting test keeps false alarms
            within α; replaying logged production equals re-running it; the judge budget holds;
            alerts are signed and delivered; and the live proxy never changes a production response.
          </CardDescription>
        </div>
        <Button
          onClick={() =>
            run.mutate(undefined, {
              onSuccess: (r) => {
                const ok = r.checks.every((c) => c.passed)
                toast[ok ? "success" : "error"](`Self-test ${ok ? "passed" : "failed"}`)
              },
              onError: (e) => toast.error(e.message),
            })
          }
          disabled={run.isPending}
        >
          {run.isPending ? <Loader2 className="animate-spin" /> : <Play />}
          {run.isPending ? "Running (≈1 min)…" : report ? "Re-run (quick)" : "Run self-test"}
        </Button>
      </CardHeader>
      <CardContent>
        {report ? (
          <div className="space-y-2">
            <p className="text-sm text-muted-foreground">
              {report.checks.filter((c) => c.passed).length}/{report.checks.length} checks passed ·{" "}
              {report.quick ? "quick" : "full"} run on {fmtInt(report.traffic_requests)} requests ·{" "}
              {formatDateTime(report.created_at)} · {report.duration_s.toFixed(1)} s
            </p>
            <div className="w-0 min-w-full overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Check</TableHead>
                    <TableHead>Observed</TableHead>
                    <TableHead />
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {report.checks.map((c) => (
                    <TableRow key={c.name}>
                      <TableCell className="align-top font-mono text-xs">{c.name}</TableCell>
                      <TableCell className="max-w-3xl text-sm whitespace-normal">
                        {c.detail}
                      </TableCell>
                      <TableCell className="align-top">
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
            Run it here (quick, about a minute) or with{" "}
            <code>uv run shadow-eval selftest --save</code> for the full 100,000-request run.
          </EmptyState>
        )}
      </CardContent>
    </Card>
  )
}
