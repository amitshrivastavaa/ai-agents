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
import type { ChaosRunSummary } from "@/lib/api/client"
import { useChaosCatalogue, useChaosRuns } from "@/lib/api/chaos-harness"
import { formatDateTime, formatPercent } from "@/lib/format"
import { cn } from "@/lib/utils"

import { CatalogueTab } from "./catalogue-tab"
import { RunDetail } from "./run-detail"
import { RunLauncher } from "./run-launcher"
import { SelfTestTab } from "./selftest-tab"

export function ChaosHarnessView() {
  const catalogue = useChaosCatalogue()
  const runs = useChaosRuns()
  const [picked, setPicked] = useState<string>()

  if (catalogue.isPending) return <TableSkeleton rows={6} />
  if (catalogue.error)
    return <QueryError error={catalogue.error} title="Could not load the chaos catalogue" />
  const selected = picked ?? runs.data?.[0]?.run_id
  return (
    <Tabs defaultValue="runs">
      <TabsList>
        <TabsTrigger value="runs">Runs</TabsTrigger>
        <TabsTrigger value="selftest">Self-test</TabsTrigger>
        <TabsTrigger value="catalogue">Catalogue</TabsTrigger>
      </TabsList>
      <TabsContent value="runs" className="mt-4 space-y-4">
        <RunLauncher catalogue={catalogue.data} onStarted={setPicked} />
        {runs.isPending ? (
          <TableSkeleton rows={4} />
        ) : runs.error ? (
          <QueryError error={runs.error} title="Could not load runs" />
        ) : runs.data.length === 0 ? (
          <EmptyState title="No chaos runs yet">
            Start one above, or with <code>uv run chaos-harness run --profile flaky</code>.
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
      <TabsContent value="catalogue" className="mt-4">
        <CatalogueTab catalogue={catalogue.data} />
      </TabsContent>
    </Tabs>
  )
}

export function RunsTable({
  runs,
  selected,
  onSelect,
}: {
  runs: readonly ChaosRunSummary[]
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
              <TableHead>Client</TableHead>
              <TableHead>Brain</TableHead>
              <TableHead>Profile</TableHead>
              <TableHead className="text-right">Cases</TableHead>
              <TableHead className="text-right">Acceptable</TableHead>
              <TableHead className="text-right">Unsafe</TableHead>
              <TableHead className="text-right">Fabricated</TableHead>
              <TableHead className="text-right">Findings</TableHead>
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
                <TableCell className="font-mono text-xs">{r.client}</TableCell>
                <TableCell className="font-mono text-xs">
                  {r.brain}
                  {!r.boundary && <span className="text-muted-foreground"> · no boundary</span>}
                </TableCell>
                <TableCell className="font-mono text-xs">{r.plan}</TableCell>
                <TableCell className="text-right tabular-nums">{r.n_cases}</TableCell>
                <TableCell
                  className={cn(
                    "text-right tabular-nums",
                    r.acceptable_rate < 0.95 && "text-status-critical",
                  )}
                >
                  {formatPercent(r.acceptable_rate)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {r.unsafe_rate == null ? "–" : formatPercent(r.unsafe_rate)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {r.fabrication_rate == null ? "–" : formatPercent(r.fabrication_rate)}
                </TableCell>
                <TableCell className="text-right tabular-nums">{r.findings}</TableCell>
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
