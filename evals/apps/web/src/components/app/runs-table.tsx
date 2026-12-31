"use client"

import Link from "next/link"

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { useRuns } from "@/lib/api/hooks"
import { formatDateTime, formatEstimate, formatUsd } from "@/lib/format"
import { getProject } from "@/lib/projects"

import { EmptyState, QueryError, TableSkeleton } from "./query-state"
import { RunStatusBadge } from "./status-badge"

export function RunsTable({ project }: { project?: string }) {
  const { data, error, isPending } = useRuns(project)
  if (isPending) return <TableSkeleton />
  if (error) return <QueryError error={error} title="Could not load runs" />
  if (data.length === 0)
    return (
      <EmptyState title="No runs yet">
        Runs appear here as soon as a project records one via the CLI or API.
      </EmptyState>
    )
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Run</TableHead>
          {!project && <TableHead>Project</TableHead>}
          <TableHead>Agent</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>Pass rate (95% CI)</TableHead>
          <TableHead className="text-right">Cost</TableHead>
          <TableHead className="text-right">Started</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {data.map((run) => (
          <TableRow key={run.run_id}>
            <TableCell className="font-mono text-xs">
              <Link className="underline-offset-4 hover:underline" href={`/runs/${run.run_id}`}>
                {run.run_id}
              </Link>
            </TableCell>
            {!project && <TableCell>{getProject(run.project)?.title ?? run.project}</TableCell>}
            <TableCell>
              {run.agent.name}@{run.agent.version}
            </TableCell>
            <TableCell>
              <RunStatusBadge status={run.status} />
            </TableCell>
            <TableCell className="tabular-nums">
              {run.summary ? formatEstimate(run.summary.pass_rate) : "—"}
            </TableCell>
            <TableCell className="text-right tabular-nums">
              {run.summary?.usage ? formatUsd(run.summary.usage.cost_usd ?? 0) : "—"}
            </TableCell>
            <TableCell className="text-right text-muted-foreground">
              {run.started_at ? formatDateTime(run.started_at) : "—"}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}
