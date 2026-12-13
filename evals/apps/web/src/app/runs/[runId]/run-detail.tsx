"use client"

import { QueryError, TableSkeleton } from "@/components/app/query-state"
import { PageHeader } from "@/components/app/page-header"
import { RunStatusBadge } from "@/components/app/status-badge"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { useRun, useRunResults } from "@/lib/api/hooks"
import { formatEstimate, formatUsd } from "@/lib/format"
import { getProject } from "@/lib/projects"

export function RunDetail({ runId }: { runId: string }) {
  const run = useRun(runId)
  const results = useRunResults(runId)

  if (run.isPending) return <TableSkeleton rows={8} />
  if (run.error) return <QueryError error={run.error} title="Could not load run" />

  const r = run.data
  const s = r.summary
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={getProject(r.project)?.title ?? r.project}
        title={r.suite}
        description={
          <span className="font-mono text-xs">
            {r.run_id} · {r.agent.name}@{r.agent.version} · config {r.config_hash} · seed {r.seed}
          </span>
        }
        actions={<RunStatusBadge status={r.status} />}
      />
      {s && (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <Card>
            <CardHeader>
              <CardDescription>Pass rate (95% CI)</CardDescription>
              <CardTitle className="tabular-nums">{formatEstimate(s.pass_rate)}</CardTitle>
            </CardHeader>
          </Card>
          <Card>
            <CardHeader>
              <CardDescription>Cases</CardDescription>
              <CardTitle className="tabular-nums">
                {s.n_passed} pass · {s.n_failed} fail · {s.n_errored} error
              </CardTitle>
            </CardHeader>
          </Card>
          <Card>
            <CardHeader>
              <CardDescription>Cost</CardDescription>
              <CardTitle className="tabular-nums">{formatUsd(s.usage?.cost_usd ?? 0)}</CardTitle>
            </CardHeader>
          </Card>
          <Card>
            <CardHeader>
              <CardDescription>Dataset</CardDescription>
              <CardTitle className="truncate font-mono text-sm">
                {r.dataset_name ?? "—"} {r.dataset_fingerprint ? `· ${r.dataset_fingerprint}` : ""}
              </CardTitle>
            </CardHeader>
          </Card>
        </div>
      )}
      <Card>
        <CardHeader>
          <CardTitle>Case results</CardTitle>
        </CardHeader>
        <CardContent>
          {results.isPending && <TableSkeleton />}
          {results.error && <QueryError error={results.error} />}
          {results.data && (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Case</TableHead>
                  <TableHead>Verdict</TableHead>
                  <TableHead className="text-right">Score</TableHead>
                  <TableHead>Findings</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {results.data.map(({ grade }) => (
                  <TableRow key={grade.case_id}>
                    <TableCell className="font-mono text-xs">{grade.case_id}</TableCell>
                    <TableCell>
                      <Badge variant={grade.verdict === "pass" ? "default" : "destructive"}>
                        {grade.verdict}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {grade.score.toFixed(3)}
                    </TableCell>
                    <TableCell className="text-sm text-muted-foreground">
                      {(grade.findings ?? []).map((f) => f.code).join(", ") || "—"}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
