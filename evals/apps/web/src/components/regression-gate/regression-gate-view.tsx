"use client"

import { useState } from "react"

import { QueryError, TableSkeleton } from "@/components/app/query-state"
import { Badge } from "@/components/ui/badge"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { useGolden } from "@/lib/api/regression-gate"

import { ChecksTab } from "./checks-tab"
import { OverviewTab } from "./overview-tab"
import { SelfTestTab } from "./selftest-tab"

export function RegressionGateView() {
  const golden = useGolden()
  const [tab, setTab] = useState("overview")
  const [checkId, setCheckId] = useState<string>()
  const openCheck = (id: string) => {
    setCheckId(id)
    setTab("checks")
  }

  if (golden.isPending) return <TableSkeleton rows={6} />
  if (golden.error)
    return <QueryError error={golden.error} title="Could not load the golden store" />
  const m = golden.data.manifest
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <Badge variant="secondary">golden {m.name}</Badge>
        <span className="font-mono text-xs text-muted-foreground">fingerprint {m.fingerprint}</span>
        <span className="font-mono text-xs text-muted-foreground">
          {m.n_cases} cases · {m.driver}
        </span>
      </div>
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList>
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="checks">Checks</TabsTrigger>
          <TabsTrigger value="selftest">Self-test</TabsTrigger>
        </TabsList>
        <TabsContent value="overview" className="mt-4">
          <OverviewTab golden={golden.data} onOpenCheck={openCheck} />
        </TabsContent>
        <TabsContent value="checks" className="mt-4">
          <ChecksTab selected={checkId} onSelect={setCheckId} />
        </TabsContent>
        <TabsContent value="selftest" className="mt-4">
          <SelfTestTab onOpenCheck={openCheck} />
        </TabsContent>
      </Tabs>
    </div>
  )
}
