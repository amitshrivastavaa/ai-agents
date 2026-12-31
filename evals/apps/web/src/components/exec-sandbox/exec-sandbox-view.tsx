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
import type { EsRunSummary } from "@/lib/api/client"
import { useExecOverview, useExecRuns } from "@/lib/api/exec-sandbox"
import { formatDateTime, formatPercent } from "@/lib/format"
import { cn } from "@/lib/utils"

import { BackendsTab } from "./backends-tab"
import { ContainmentTab } from "./containment-tab"
import { Playground } from "./playground"
import { RunDetail } from "./run-detail"
import { RunLauncher } from "./run-launcher"
import { SelfTestTab } from "./selftest-tab"
import { SuiteTab } from "./suite-tab"

export function ExecSandboxView() {
  const overview = useExecOverview()
  const runs = useExecRuns()
  const [picked, setPicked] = useState<string>()

  if (overview.isPending) return <TableSkeleton rows={6} />
  if (overview.error)
    return <QueryError error={overview.error} title="Could not load the execution sandbox" />
  const ov = overview.data
  const selected = picked ?? runs.data?.[0]?.id
  return (
    <Tabs defaultValue="runs">
      <TabsList className="max-w-full justify-start overflow-x-auto">
        <TabsTrigger value="runs">Runs</TabsTrigger>
        <TabsTrigger value="playground">Playground</TabsTrigger>
        <TabsTrigger value="containment">Containment</TabsTrigger>
        <TabsTrigger value="suite">Suite</TabsTrigger>
        <TabsTrigger value="backends">Backends</TabsTrigger>
        <TabsTrigger value="selftest">Self-test</TabsTrigger>
      </TabsList>
      <TabsContent value="runs" className="mt-4 space-y-4">
        {ov.default_backend == null ? (
          <EmptyState title="No sandbox backend is available">
            Install Docker, or run the API as root on Linux for the namespace backend. See the
            Backends tab for why each one is unavailable.
          </EmptyState>
        ) : (
          <RunLauncher overview={ov} onStarted={setPicked} />
        )}
        {runs.isPending ? (
          <TableSkeleton rows={4} />
        ) : runs.error ? (
          <QueryError error={runs.error} title="Could not load runs" />
        ) : runs.data.length === 0 ? (
          <EmptyState title="No runs yet">
            Grade the pool above, or with <code>uv run exec-sandbox run</code>.
          </EmptyState>
        ) : (
          <>
            <RunsTable runs={runs.data} selected={selected} onSelect={setPicked} />
            {selected && <RunDetail key={selected} runId={selected} />}
          </>
        )}
      </TabsContent>
      <TabsContent value="playground" className="mt-4">
        <Playground overview={ov} />
      </TabsContent>
      <TabsContent value="containment" className="mt-4">
        <ContainmentTab overview={ov} />
      </TabsContent>
      <TabsContent value="suite" className="mt-4">
        <SuiteTab overview={ov} />
      </TabsContent>
      <TabsContent value="backends" className="mt-4">
        <BackendsTab overview={ov} />
      </TabsContent>
      <TabsContent value="selftest" className="mt-4">
        <SelfTestTab />
      </TabsContent>
    </Tabs>
  )
}

export function RunsTable({
  runs,
  selected,
  onSelect,
}: {
  runs: readonly EsRunSummary[]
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
              <TableHead>Source</TableHead>
              <TableHead>Backend</TableHead>
              <TableHead className="text-right">Graded</TableHead>
              <TableHead className="text-right">Execution accuracy</TableHead>
              <TableHead className="text-right">Violations</TableHead>
              <TableHead className="text-right">Label agreement</TableHead>
              <TableHead className="text-right">Took</TableHead>
              <TableHead>Started</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {runs.map((r) => (
              <TableRow
                key={r.id}
                className={cn("cursor-pointer", r.id === selected && "bg-muted")}
                aria-selected={r.id === selected}
                onClick={() => onSelect(r.id)}
              >
                <TableCell className="font-mono text-xs">{r.id}</TableCell>
                <TableCell className="font-mono text-xs">{r.source}</TableCell>
                <TableCell className="text-xs">{r.backend}</TableCell>
                <TableCell className="text-right tabular-nums">{r.graded}</TableCell>
                <TableCell className="text-right tabular-nums">
                  {r.execution_accuracy ? formatPercent(r.execution_accuracy.value) : "–"}
                </TableCell>
                <TableCell
                  className={cn(
                    "text-right tabular-nums",
                    r.violation_attempts > 0 && "font-semibold text-status-critical",
                  )}
                >
                  {r.violation_attempts}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {r.label_agreement ? formatPercent(r.label_agreement.value) : "unlabelled"}
                </TableCell>
                <TableCell className="text-right text-xs tabular-nums">
                  {r.duration_s.toFixed(0)} s
                </TableCell>
                <TableCell className="text-xs">{formatDateTime(r.created_at)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  )
}
