"use client"

import { useState } from "react"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Badge } from "@/components/ui/badge"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import type { DatasetSummary } from "@/lib/api/client"
import { type DatasetKey, useDatasets } from "@/lib/api/golden"

import { BaselinesTab } from "./baselines-tab"
import { CasesTab } from "./cases-tab"
import { OverviewTab } from "./overview-tab"
import { QualityTab } from "./quality-tab"

const keyOf = (d: DatasetSummary) => `${d.name}@${d.version}`

function defaultDataset(datasets: DatasetSummary[]): DatasetSummary {
  // Prefer the committed release; otherwise the newest local build.
  return datasets.find((d) => d.packaged) ?? datasets[datasets.length - 1]
}

export function GoldenDatasetView() {
  const { data, error, isPending } = useDatasets()
  const [selected, setSelected] = useState<string>()

  if (isPending) return <TableSkeleton rows={6} />
  if (error) return <QueryError error={error} title="Could not load datasets" />
  if (data.length === 0)
    return (
      <EmptyState title="No datasets yet">
        Build one with <code>golden-dataset build</code>.
      </EmptyState>
    )

  const current = data.find((d) => keyOf(d) === selected) ?? defaultDataset(data)
  const ds: DatasetKey = { name: current.name, version: current.version }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <Select value={keyOf(current)} onValueChange={setSelected}>
          <SelectTrigger className="w-72" aria-label="Dataset">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {data.map((d) => (
              <SelectItem key={keyOf(d)} value={keyOf(d)}>
                {d.name}@{d.version}
                <span className="text-muted-foreground">
                  {d.packaged ? " · release" : " · local"}
                </span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <span className="font-mono text-xs text-muted-foreground">
          fingerprint {current.fingerprint}
        </span>
        {current.signed ? (
          <Badge variant="secondary">signed</Badge>
        ) : (
          <Badge variant="outline">unsigned</Badge>
        )}
        {current.lineage > 0 && <Badge variant="outline">{current.lineage} ingest(s)</Badge>}
      </div>

      <Tabs defaultValue="overview" key={keyOf(current)}>
        <TabsList>
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="cases">Cases</TabsTrigger>
          <TabsTrigger value="baselines">Baselines</TabsTrigger>
          <TabsTrigger value="quality">Quality</TabsTrigger>
        </TabsList>
        <TabsContent value="overview" className="pt-2">
          <OverviewTab dataset={ds} />
        </TabsContent>
        <TabsContent value="cases" className="pt-2">
          <CasesTab dataset={ds} />
        </TabsContent>
        <TabsContent value="baselines" className="pt-2">
          <BaselinesTab dataset={ds} />
        </TabsContent>
        <TabsContent value="quality" className="pt-2">
          <QualityTab dataset={ds} />
        </TabsContent>
      </Tabs>
    </div>
  )
}
