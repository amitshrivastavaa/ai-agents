"use client"

import { useState } from "react"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Field } from "@/components/redteam-fuzzer/fields"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import type { JpRun } from "@/lib/api/client"
import { usePanelOverview, usePanelRun, usePanelRuns } from "@/lib/api/judge-panel"
import { formatDateTime } from "@/lib/format"

import { BiasTab } from "./bias-tab"
import { CalibrationTab } from "./calibration-tab"
import { CellsTab } from "./cells-tab"
import { PairsTab } from "./pairs-tab"
import { fmtK, SimulatedBanner } from "./primitives"
import { QueueTab } from "./queue-tab"
import { RubricTab } from "./rubric-tab"
import { RunLauncher } from "./run-launcher"
import { SelfTestTab } from "./selftest-tab"
import { SummaryTab } from "./summary-tab"

export function JudgePanelView() {
  const overview = usePanelOverview()
  const runs = usePanelRuns()
  const [picked, setPicked] = useState<string>()
  const selected = picked ?? runs.data?.[0]?.id
  const run = usePanelRun(selected)

  if (overview.isPending) return <TableSkeleton rows={6} />
  if (overview.error)
    return <QueryError error={overview.error} title="Could not load the judge panel" />
  const ov = overview.data

  const needRun = (body: (r: JpRun) => React.ReactNode) =>
    !selected ? (
      <EmptyState title="No panel run yet">
        Start one on the Panel tab, or with <code>uv run judge-panel run --save</code>.
      </EmptyState>
    ) : run.isPending ? (
      <TableSkeleton rows={6} />
    ) : run.error ? (
      <QueryError error={run.error} title="Could not load the run" />
    ) : (
      body(run.data)
    )

  return (
    <div className="space-y-4">
      {runs.data && runs.data.length > 0 && (
        <div className="w-full max-w-xl [&>label]:block">
          <Field
            label="Run"
            value={selected ?? ""}
            onChange={setPicked}
            width="w-full"
            options={runs.data.map((r) => ({
              value: r.id,
              label: `${r.name} · κ ${fmtK(r.panel_kappa)} vs ${fmtK(r.experts_kappa)} · ${r.passed ? "pass" : "fail"} · ${formatDateTime(r.created_at)}`,
            }))}
          />
        </div>
      )}
      {runs.error && <QueryError error={runs.error} title="Could not load runs" />}
      <Tabs defaultValue="panel">
        <TabsList className="max-w-full justify-start overflow-x-auto">
          <TabsTrigger value="panel">Panel</TabsTrigger>
          <TabsTrigger value="bias">Judges &amp; bias</TabsTrigger>
          <TabsTrigger value="calibration">Calibration</TabsTrigger>
          <TabsTrigger value="queue">Review queue</TabsTrigger>
          <TabsTrigger value="cells">Cells</TabsTrigger>
          <TabsTrigger value="pairs">Pairs</TabsTrigger>
          <TabsTrigger value="rubric">Rubric</TabsTrigger>
          <TabsTrigger value="selftest">Self-test</TabsTrigger>
        </TabsList>
        <TabsContent value="panel" className="mt-4 space-y-4">
          {!selected && <SimulatedBanner />}
          <RunLauncher overview={ov} onStarted={setPicked} />
          {needRun((r) => (
            <SummaryTab key={r.id} run={r} />
          ))}
        </TabsContent>
        <TabsContent value="bias" className="mt-4">
          {needRun((r) => (
            <BiasTab key={r.id} run={r} />
          ))}
        </TabsContent>
        <TabsContent value="calibration" className="mt-4">
          {needRun((r) => (
            <CalibrationTab key={r.id} run={r} />
          ))}
        </TabsContent>
        <TabsContent value="queue" className="mt-4">
          {needRun((r) => (
            <QueueTab key={r.id} run={r} />
          ))}
        </TabsContent>
        <TabsContent value="cells" className="mt-4">
          {needRun((r) => (
            <CellsTab key={r.id} run={r} />
          ))}
        </TabsContent>
        <TabsContent value="pairs" className="mt-4">
          {needRun((r) => (
            <PairsTab key={r.id} run={r} />
          ))}
        </TabsContent>
        <TabsContent value="rubric" className="mt-4">
          <RubricTab rubric={ov.rubric} />
        </TabsContent>
        <TabsContent value="selftest" className="mt-4">
          <SelfTestTab />
        </TabsContent>
      </Tabs>
    </div>
  )
}
