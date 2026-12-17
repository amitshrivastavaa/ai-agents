"use client"

import { useState } from "react"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Field } from "@/components/redteam-fuzzer/fields"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { useMinerOverview, useMinerStudies, useMinerStudy } from "@/lib/api/disagreement-miner"
import { formatDateTime } from "@/lib/format"

import { AnnotatorsTab } from "./annotators-tab"
import { DatasetsTab } from "./datasets-tab"
import { Explorer } from "./explorer"
import { RubricTab } from "./rubric-tab"
import { SelfTestTab } from "./selftest-tab"
import { StudyLauncher } from "./study-launcher"
import { StudySummary } from "./study-summary"

export function DisagreementMinerView() {
  const overview = useMinerOverview()
  const studies = useMinerStudies()
  const [picked, setPicked] = useState<string>()
  const selected = picked ?? studies.data?.[0]?.id
  const study = useMinerStudy(selected)

  if (overview.isPending) return <TableSkeleton rows={6} />
  if (overview.error)
    return <QueryError error={overview.error} title="Could not load the disagreement miner" />
  const ov = overview.data

  const needStudy = (body: React.ReactNode) =>
    !selected ? (
      <EmptyState title="No study yet">
        Run one on the Study tab, or with <code>uv run disagreement-miner study</code>.
      </EmptyState>
    ) : study.isPending ? (
      <TableSkeleton rows={6} />
    ) : study.error ? (
      <QueryError error={study.error} title="Could not load the study" />
    ) : (
      body
    )

  return (
    <div className="space-y-4">
      {studies.data && studies.data.length > 0 && (
        <div className="w-full max-w-md [&>label]:block">
          <Field
            label="Study"
            value={selected ?? ""}
            onChange={setPicked}
            width="w-full"
            options={studies.data.map((s) => ({
              value: s.id,
              label: `${s.id} · ${s.labelset_name} · ${s.judge} · ${formatDateTime(s.created_at)}`,
            }))}
          />
        </div>
      )}
      <Tabs defaultValue="study">
        <TabsList className="max-w-full justify-start overflow-x-auto">
          <TabsTrigger value="study">Study</TabsTrigger>
          <TabsTrigger value="explorer">Explorer</TabsTrigger>
          <TabsTrigger value="rubric">Rubric</TabsTrigger>
          <TabsTrigger value="datasets">Label sets</TabsTrigger>
          <TabsTrigger value="annotators">Annotators</TabsTrigger>
          <TabsTrigger value="selftest">Self-test</TabsTrigger>
        </TabsList>
        <TabsContent value="study" className="mt-4 space-y-4">
          <StudyLauncher onStarted={setPicked} />
          {studies.error && <QueryError error={studies.error} title="Could not load studies" />}
          {needStudy(study.data && <StudySummary study={study.data} overview={ov} />)}
        </TabsContent>
        <TabsContent value="explorer" className="mt-4">
          {needStudy(
            study.data && <Explorer key={study.data.id} study={study.data} overview={ov} />,
          )}
        </TabsContent>
        <TabsContent value="rubric" className="mt-4">
          {needStudy(
            study.data && <RubricTab key={study.data.id} study={study.data} overview={ov} />,
          )}
        </TabsContent>
        <TabsContent value="datasets" className="mt-4">
          <DatasetsTab />
        </TabsContent>
        <TabsContent value="annotators" className="mt-4">
          {needStudy(study.data && <AnnotatorsTab study={study.data} overview={ov} />)}
        </TabsContent>
        <TabsContent value="selftest" className="mt-4">
          <SelfTestTab overview={ov} />
        </TabsContent>
      </Tabs>
    </div>
  )
}
