"use client"

import { useState } from "react"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Field } from "@/components/redteam-fuzzer/fields"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { useFinopsOverview, useFinopsSweep, useFinopsSweeps } from "@/lib/api/finops-pareto"
import { formatDateTime, formatPercent } from "@/lib/format"

import { CasesTab } from "./cases-tab"
import { ConfigsTab } from "./configs-tab"
import { CostModelTab } from "./cost-model-tab"
import { FrontierTab } from "./frontier-tab"
import { SelfTestTab } from "./selftest-tab"
import { SweepLauncher } from "./sweep-launcher"

export function FinopsParetoView() {
  const overview = useFinopsOverview()
  const sweeps = useFinopsSweeps()
  const [picked, setPicked] = useState<string>()
  const selected = picked ?? sweeps.data?.[0]?.id
  const sweep = useFinopsSweep(selected)

  if (overview.isPending) return <TableSkeleton rows={6} />
  if (overview.error)
    return <QueryError error={overview.error} title="Could not load FinOps Pareto" />
  const ov = overview.data

  const needSweep = (body: (s: NonNullable<typeof sweep.data>) => React.ReactNode) =>
    !selected ? (
      <EmptyState title="No sweep yet">
        Run one on the Frontier tab, or with <code>uv run finops-pareto sweep</code>.
      </EmptyState>
    ) : sweep.isPending ? (
      <TableSkeleton rows={6} />
    ) : sweep.error ? (
      <QueryError error={sweep.error} title="Could not load the sweep" />
    ) : (
      body(sweep.data)
    )

  return (
    <div className="space-y-4">
      {sweeps.data && sweeps.data.length > 0 && (
        <div className="w-full max-w-md [&>label]:block">
          <Field
            label="Sweep"
            value={selected ?? ""}
            onChange={setPicked}
            width="w-full"
            options={sweeps.data.map((s) => ({
              value: s.id,
              label: `${s.id} · ${s.simulated ? "simulated" : "live"} · n=${s.n_cases} · ${formatPercent(s.target)} · ${formatDateTime(s.created_at)}`,
            }))}
          />
        </div>
      )}
      <Tabs defaultValue="frontier">
        <TabsList className="max-w-full justify-start overflow-x-auto">
          <TabsTrigger value="frontier">Frontier</TabsTrigger>
          <TabsTrigger value="configs">Configs</TabsTrigger>
          <TabsTrigger value="cases">Cases</TabsTrigger>
          <TabsTrigger value="cost-model">Cost model</TabsTrigger>
          <TabsTrigger value="selftest">Self-test</TabsTrigger>
        </TabsList>
        <TabsContent value="frontier" className="mt-4 space-y-4">
          <SweepLauncher overview={ov} onStarted={setPicked} />
          {sweeps.error && <QueryError error={sweeps.error} title="Could not load sweeps" />}
          {needSweep((s) => (
            <FrontierTab key={s.id} sweep={s} />
          ))}
        </TabsContent>
        <TabsContent value="configs" className="mt-4">
          {needSweep((s) => (
            <ConfigsTab sweep={s} />
          ))}
        </TabsContent>
        <TabsContent value="cases" className="mt-4">
          {needSweep((s) => (
            <CasesTab key={s.id} sweep={s} />
          ))}
        </TabsContent>
        <TabsContent value="cost-model" className="mt-4">
          <CostModelTab overview={ov} />
        </TabsContent>
        <TabsContent value="selftest" className="mt-4">
          <SelfTestTab />
        </TabsContent>
      </Tabs>
    </div>
  )
}
