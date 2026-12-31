"use client"

import { AlertTriangle } from "lucide-react"

import { QueryError, TableSkeleton } from "@/components/app/query-state"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { useSuite } from "@/lib/api/trajectory"

import { ExplorerTab } from "./explorer-tab"
import { OverviewTab } from "./overview-tab"
import { RunsTab } from "./runs-tab"
import { SelfTestTab } from "./selftest-tab"

export function TrajectoryGraderView() {
  const suite = useSuite()
  if (suite.isPending) return <TableSkeleton rows={6} />
  if (suite.error) return <QueryError error={suite.error} title="Could not load the suite" />
  const m = suite.data.manifest
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <Badge variant="secondary">
          {m.name}@{m.version}
        </Badge>
        <span className="font-mono text-xs text-muted-foreground">fingerprint {m.fingerprint}</span>
        {Object.entries(m.agent_sources).map(([agent, digest]) => (
          <span key={agent} className="font-mono text-xs text-muted-foreground">
            {agent}@{digest}
          </span>
        ))}
      </div>
      {suite.data.stale_agents.length > 0 && (
        <Alert>
          <AlertTriangle />
          <AlertTitle>Agent sources changed since this suite was built</AlertTitle>
          <AlertDescription>
            {suite.data.stale_agents.join(", ")} changed. Reference paths may no longer match the
            agent&apos;s tools; rebuild with <code>trajectory-grader suite build</code> and review
            the diff.
          </AlertDescription>
        </Alert>
      )}
      <Tabs defaultValue="overview">
        <TabsList>
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="explorer">Explorer</TabsTrigger>
          <TabsTrigger value="selftest">Self-test</TabsTrigger>
          <TabsTrigger value="runs">Runs</TabsTrigger>
        </TabsList>
        <TabsContent value="overview" className="mt-4">
          <OverviewTab suite={suite.data} />
        </TabsContent>
        <TabsContent value="explorer" className="mt-4">
          <ExplorerTab />
        </TabsContent>
        <TabsContent value="selftest" className="mt-4">
          <SelfTestTab />
        </TabsContent>
        <TabsContent value="runs" className="mt-4">
          <RunsTab />
        </TabsContent>
      </Tabs>
    </div>
  )
}
