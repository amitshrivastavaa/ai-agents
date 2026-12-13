import { Suspense } from "react"

import { TableSkeleton } from "@/components/app/query-state"

import { RunDetail } from "./run-detail"

async function RunDetailFromParams({ params }: { params: PageProps<"/runs/[runId]">["params"] }) {
  const { runId } = await params
  return <RunDetail runId={runId} />
}

export default function RunPage({ params }: PageProps<"/runs/[runId]">) {
  return (
    <Suspense fallback={<TableSkeleton rows={8} />}>
      <RunDetailFromParams params={params} />
    </Suspense>
  )
}
