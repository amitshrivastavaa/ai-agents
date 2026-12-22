"use client"

import { useState } from "react"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Field } from "@/components/redteam-fuzzer/fields"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import type { FtStudy } from "@/lib/api/client"
import { useFtOverview, useFtStudies, useFtStudy } from "@/lib/api/framework-teardown"
import { formatDateTime } from "@/lib/format"

import { DriftTab } from "./drift-tab"
import { EpisodesTab } from "./episodes-tab"
import { MethodTab } from "./method-tab"
import { fmtInt, FRAMEWORK, NoModelBanner } from "./primitives"
import { ResultsTab } from "./results-tab"
import { SelfTestTab } from "./selftest-tab"
import { StudyLauncher } from "./study-launcher"
import { VersionsTab } from "./versions-tab"

export function FrameworkTeardownView() {
  const overview = useFtOverview()
  const studies = useFtStudies()
  const [picked, setPicked] = useState<string>()
  // Default to the latest confirmatory study, else the latest of any kind.
  const selected = picked ?? (studies.data?.find((s) => s.confirmatory) ?? studies.data?.[0])?.id
  const study = useFtStudy(selected)

  if (overview.isPending) return <TableSkeleton rows={6} />
  if (overview.error)
    return <QueryError error={overview.error} title="Could not load the framework teardown" />
  const ov = overview.data

  const needStudy = (body: (s: FtStudy) => React.ReactNode) =>
    !selected ? (
      <EmptyState title="No study yet">
        Start one on the Results tab, or with <code>uv run framework-teardown run</code>.
      </EmptyState>
    ) : study.isPending ? (
      <TableSkeleton rows={6} />
    ) : study.error ? (
      <QueryError error={study.error} title="Could not load the study" />
    ) : (
      body(study.data)
    )

  return (
    <div className="space-y-4">
      <p className="max-w-4xl text-sm text-muted-foreground">
        A pre-registered teardown of {FRAMEWORK}: five failure hypotheses, each tested against a
        minimal reference loop on {ov.environments.length} pinned versions.
      </p>
      {studies.data && studies.data.length > 0 && (
        <div className="w-full max-w-2xl [&>label]:block">
          <Field
            label="Study"
            value={selected ?? ""}
            onChange={setPicked}
            width="w-full"
            options={studies.data.map((s) => ({
              value: s.id,
              label: `${s.confirmatory ? "Confirmatory" : `Exploratory ${Math.round(s.scale * 100)}%`} · ${s.supported.length ? `${s.supported.join(", ")} supported` : "none supported"} · ${fmtInt(s.episodes)} episodes · ${formatDateTime(s.created_at)}`,
            }))}
          />
        </div>
      )}
      {studies.error && <QueryError error={studies.error} title="Could not load studies" />}
      <Tabs defaultValue="results">
        <TabsList className="max-w-full justify-start overflow-x-auto">
          <TabsTrigger value="results">Results</TabsTrigger>
          <TabsTrigger value="drift">Drift curves</TabsTrigger>
          <TabsTrigger value="versions">Versions</TabsTrigger>
          <TabsTrigger value="episodes">Episodes</TabsTrigger>
          <TabsTrigger value="method">Method</TabsTrigger>
          <TabsTrigger value="selftest">Self-test</TabsTrigger>
        </TabsList>
        <TabsContent value="results" className="mt-4 space-y-4">
          <NoModelBanner compact={!!selected} />
          {needStudy((s) => (
            <ResultsTab key={s.id} study={s} overview={ov} />
          ))}
          <StudyLauncher overview={ov} onFinished={setPicked} />
        </TabsContent>
        <TabsContent value="drift" className="mt-4">
          {needStudy((s) => (
            <DriftTab key={s.id} study={s} overview={ov} />
          ))}
        </TabsContent>
        <TabsContent value="versions" className="mt-4">
          {needStudy((s) => (
            <VersionsTab key={s.id} study={s} overview={ov} />
          ))}
        </TabsContent>
        <TabsContent value="episodes" className="mt-4">
          {needStudy((s) => (
            <EpisodesTab key={s.id} study={s} overview={ov} />
          ))}
        </TabsContent>
        <TabsContent value="method" className="mt-4">
          <MethodTab study={study.data} />
        </TabsContent>
        <TabsContent value="selftest" className="mt-4">
          <SelfTestTab report={ov.selftest} />
        </TabsContent>
      </Tabs>
    </div>
  )
}
