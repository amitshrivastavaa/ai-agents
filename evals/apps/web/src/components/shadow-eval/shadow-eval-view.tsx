"use client"

import { useState } from "react"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Field } from "@/components/redteam-fuzzer/fields"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import type { ShExperiment } from "@/lib/api/client"
import { useShadowExperiment, useShadowExperiments, useShadowOverview } from "@/lib/api/shadow-eval"
import { formatDateTime } from "@/lib/format"

import { CalibrationTab } from "./calibration-tab"
import { ExperimentLauncher } from "./experiment-launcher"
import { MonitorTab } from "./monitor-tab"
import { PairsTab } from "./pairs-tab"
import { DECISION, fmtInt } from "./primitives"
import { SelfTestTab } from "./selftest-tab"
import { SetupTab } from "./setup-tab"

export function ShadowEvalView() {
  const overview = useShadowOverview()
  const experiments = useShadowExperiments()
  const [picked, setPicked] = useState<string>()
  const selected = picked ?? experiments.data?.[0]?.id
  const experiment = useShadowExperiment(selected)

  if (overview.isPending) return <TableSkeleton rows={6} />
  if (overview.error)
    return <QueryError error={overview.error} title="Could not load Shadow Traffic" />
  const ov = overview.data

  const needExperiment = (body: (e: ShExperiment) => React.ReactNode) =>
    !selected ? (
      <EmptyState title="No experiment yet">
        Run one on the Monitor tab, or with <code>uv run shadow-eval simulate --save</code>.
      </EmptyState>
    ) : experiment.isPending ? (
      <TableSkeleton rows={6} />
    ) : experiment.error ? (
      <QueryError error={experiment.error} title="Could not load the experiment" />
    ) : (
      body(experiment.data)
    )

  return (
    <div className="space-y-4">
      {experiments.data && experiments.data.length > 0 && (
        <div className="w-full max-w-xl [&>label]:block">
          <Field
            label="Experiment"
            value={selected ?? ""}
            onChange={setPicked}
            width="w-full"
            options={experiments.data.map((e) => ({
              value: e.id,
              label: `${e.candidate_version} · ${DECISION[e.decision as keyof typeof DECISION]?.label ?? e.decision} · ${fmtInt(e.pairs)} pairs · ${formatDateTime(e.created_at)}`,
            }))}
          />
        </div>
      )}
      {experiments.error && (
        <QueryError error={experiments.error} title="Could not load experiments" />
      )}
      <Tabs defaultValue="monitor">
        <TabsList className="max-w-full justify-start overflow-x-auto">
          <TabsTrigger value="monitor">Monitor</TabsTrigger>
          <TabsTrigger value="pairs">Pairs</TabsTrigger>
          <TabsTrigger value="setup">Routing &amp; isolation</TabsTrigger>
          <TabsTrigger value="calibration">Calibration</TabsTrigger>
          <TabsTrigger value="selftest">Self-test</TabsTrigger>
        </TabsList>
        <TabsContent value="monitor" className="mt-4 space-y-4">
          <ExperimentLauncher overview={ov} onStarted={setPicked} />
          {needExperiment((e) => (
            <MonitorTab key={e.id} exp={e} />
          ))}
        </TabsContent>
        <TabsContent value="pairs" className="mt-4">
          {needExperiment((e) => (
            <PairsTab key={e.id} exp={e} />
          ))}
        </TabsContent>
        <TabsContent value="setup" className="mt-4">
          {needExperiment((e) => (
            <SetupTab exp={e} overview={ov} />
          ))}
        </TabsContent>
        <TabsContent value="calibration" className="mt-4">
          <CalibrationTab experiments={experiments.data ?? []} />
        </TabsContent>
        <TabsContent value="selftest" className="mt-4">
          <SelfTestTab />
        </TabsContent>
      </Tabs>
    </div>
  )
}
