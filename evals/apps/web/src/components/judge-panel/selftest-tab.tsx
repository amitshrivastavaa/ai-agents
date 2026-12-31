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
import { usePanelSelfTest, useRunPanelSelfTest } from "@/lib/api/judge-panel"
import { formatDateTime } from "@/lib/format"

import { PassBadge } from "./primitives"

export function SelfTestTab() {
  const selftest = usePanelSelfTest()
  const run = useRunPanelSelfTest()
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
            The simulated judges carry known biases; the pipeline is never told which. These checks
            pass only if it finds each one, fixes it without touching the judges that do not have
            it, routes every disagreement to review, reaches the experts&apos; agreement, and keeps
            live calls inside their cap. Each row says what a failure would catch.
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
          {run.isPending ? "Running (≈10 s)…" : report ? "Re-run" : "Run self-test"}
        </Button>
      </CardHeader>
      <CardContent>
        {report ? (
          <div className="space-y-2">
            <p className="text-sm text-muted-foreground">
              {report.checks.filter((c) => c.passed).length}/{report.checks.length} checks passed ·{" "}
              {formatDateTime(report.created_at)}
              {report.run_id && (
                <>
                  {" "}
                  · run <span className="font-mono">{report.run_id}</span>
                </>
              )}
            </p>
            <div className="w-0 min-w-full overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Check</TableHead>
                    <TableHead>Observed</TableHead>
                    <TableHead>Would catch</TableHead>
                    <TableHead />
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {report.checks.map((c) => (
                    <TableRow key={c.name}>
                      <TableCell className="align-top text-sm whitespace-nowrap">
                        {c.name}
                      </TableCell>
                      <TableCell className="max-w-2xl align-top text-sm whitespace-normal">
                        {c.detail}
                      </TableCell>
                      <TableCell className="max-w-xs align-top text-xs whitespace-normal text-muted-foreground">
                        {c.catches}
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
            Run it here or with <code>uv run judge-panel selftest --save</code>.
          </EmptyState>
        )}
      </CardContent>
    </Card>
  )
}
