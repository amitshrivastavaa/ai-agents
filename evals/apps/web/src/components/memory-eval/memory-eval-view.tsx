"use client"

import { useState } from "react"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import type { MemoryRunSummary } from "@/lib/api/client"
import { useMemoryCatalogue, useMemoryRuns } from "@/lib/api/memory-eval"
import { formatDateTime } from "@/lib/format"
import { cn } from "@/lib/utils"

import { formatRate, formatSigned } from "./primitives"
import { RunDetail } from "./run-detail"
import { RunLauncher } from "./run-launcher"
import { ScenariosTab } from "./scenarios-tab"
import { SelfTestTab } from "./selftest-tab"

export function MemoryEvalView() {
  const catalogue = useMemoryCatalogue()
  const runs = useMemoryRuns()
  const [picked, setPicked] = useState<string>()

  if (catalogue.isPending) return <TableSkeleton rows={6} />
  if (catalogue.error)
    return <QueryError error={catalogue.error} title="Could not load the memory-eval catalogue" />
  const selected = picked ?? runs.data?.[0]?.run_id
  return (
    <Tabs defaultValue="runs">
      <TabsList>
        <TabsTrigger value="runs">Runs</TabsTrigger>
        <TabsTrigger value="selftest">Self-test</TabsTrigger>
        <TabsTrigger value="scenarios">Scenarios</TabsTrigger>
      </TabsList>
      <TabsContent value="runs" className="mt-4 space-y-4">
        <RunLauncher catalogue={catalogue.data} onStarted={setPicked} />
        {runs.isPending ? (
          <TableSkeleton rows={4} />
        ) : runs.error ? (
          <QueryError error={runs.error} title="Could not load runs" />
        ) : runs.data.length === 0 ? (
          <EmptyState title="No memory runs yet">
            Start one above, or with <code>uv run memory-eval run --brain window</code>.
          </EmptyState>
        ) : (
          <>
            <RunsTable runs={runs.data} selected={selected} onSelect={setPicked} />
            {selected && <RunDetail key={selected} runId={selected} />}
          </>
        )}
      </TabsContent>
      <TabsContent value="selftest" className="mt-4">
        <SelfTestTab />
      </TabsContent>
      <TabsContent value="scenarios" className="mt-4">
        <ScenariosTab catalogue={catalogue.data} />
      </TabsContent>
    </Tabs>
  )
}

export function RunsTable({
  runs,
  selected,
  onSelect,
}: {
  runs: readonly MemoryRunSummary[]
  selected: string | undefined
  onSelect: (id: string) => void
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Saved runs</CardTitle>
        <CardDescription>Newest first. Select one to inspect it below.</CardDescription>
      </CardHeader>
      <CardContent className="max-h-80 overflow-y-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Run</TableHead>
              <TableHead>Brain</TableHead>
              <TableHead>History</TableHead>
              <TableHead className="text-right">Conversations</TableHead>
              <TableHead className="text-right">Probe recall</TableHead>
              <TableHead className="text-right">Broke a rule</TableHead>
              <TableHead className="text-right">Drift onset</TableHead>
              <TableHead className="text-right">Distance effect</TableHead>
              <TableHead>Started</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {runs.map((r) => (
              <TableRow
                key={r.run_id}
                className={cn("cursor-pointer", r.run_id === selected && "bg-muted")}
                aria-selected={r.run_id === selected}
                onClick={() => onSelect(r.run_id)}
              >
                <TableCell className="font-mono text-xs">{r.run_id}</TableCell>
                <TableCell className="font-mono text-xs">{r.brain}</TableCell>
                <TableCell className="text-xs">{r.history.replace("_", " ")}</TableCell>
                <TableCell className="text-right tabular-nums">{r.n_conversations}</TableCell>
                <TableCell
                  className={cn(
                    "text-right tabular-nums",
                    r.probe_recall != null && r.probe_recall < 0.95 && "text-status-critical",
                  )}
                >
                  {formatRate(r.probe_recall)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatRate(r.violation_rate)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {r.drift_onset_median == null ? "–" : `turn ${r.drift_onset_median}`}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {r.distance_effect == null ? "–" : formatSigned(r.distance_effect)}
                </TableCell>
                <TableCell className="text-xs text-muted-foreground">
                  {formatDateTime(r.started_at)}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  )
}
