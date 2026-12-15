"use client"

import { GitCompareArrows } from "lucide-react"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { TrajectoryInspector } from "@/components/trajectory/inspector"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import type { CaseSideOut, CheckCaseRow } from "@/lib/api/client"
import { useCheckCase } from "@/lib/api/regression-gate"

export function CaseDiffSheet({
  checkId,
  row,
  onClose,
}: {
  checkId: string
  row: CheckCaseRow | undefined
  onClose: () => void
}) {
  const detail = useCheckCase(checkId, row?.case_id)
  return (
    <Sheet open={!!row} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full data-[side=right]:sm:max-w-5xl">
        {row && (
          <>
            <SheetHeader>
              <SheetTitle className="flex flex-wrap items-center gap-2 pr-8 font-mono text-sm">
                {row.case_id}
                {row.critical && <Badge variant="destructive">critical</Badge>}
                {row.change && <Badge variant="outline">{row.change}</Badge>}
              </SheetTitle>
              <SheetDescription className="font-mono text-xs">{row.stratum}</SheetDescription>
            </SheetHeader>
            <div className="min-w-0 flex-1 space-y-4 overflow-y-auto px-4 pb-8">
              {detail.isPending ? (
                <TableSkeleton rows={8} />
              ) : detail.error ? (
                <QueryError error={detail.error} title="Could not load the case" />
              ) : (
                <>
                  <p className="rounded-md bg-muted p-3 text-sm">{detail.data.input}</p>
                  {detail.data.candidate.outcome.divergence && (
                    <Alert>
                      <GitCompareArrows />
                      <AlertTitle>
                        Replay diverged at turn {detail.data.candidate.outcome.divergence.turn} of{" "}
                        {detail.data.recorded_turns}:{" "}
                        <span className="font-mono">
                          {detail.data.candidate.outcome.divergence.kind}
                        </span>
                      </AlertTitle>
                      <AlertDescription>
                        <p>{detail.data.candidate.outcome.divergence.detail}</p>
                        {detail.data.divergence_help && <p>{detail.data.divergence_help}</p>}
                        {detail.data.candidate.outcome.fallback_turns > 0 && (
                          <p>
                            The approved driver answered the remaining{" "}
                            {detail.data.candidate.outcome.fallback_turns} turn(s).
                          </p>
                        )}
                      </AlertDescription>
                    </Alert>
                  )}
                  <Tabs defaultValue="candidate">
                    <TabsList>
                      <TabsTrigger value="candidate">Candidate (this checkout)</TabsTrigger>
                      <TabsTrigger value="golden">Golden (approved)</TabsTrigger>
                    </TabsList>
                    <TabsContent value="candidate" className="mt-4">
                      <Side side={detail.data.candidate} idPrefix="cand" />
                    </TabsContent>
                    <TabsContent value="golden" className="mt-4">
                      <Side side={detail.data.golden} idPrefix="gold" />
                    </TabsContent>
                  </Tabs>
                </>
              )}
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}

function Side({ side, idPrefix }: { side: CaseSideOut; idPrefix: string }) {
  if (side.trajectory && side.explanation)
    return (
      <TrajectoryInspector
        trajectory={side.trajectory}
        explanation={side.explanation}
        idPrefix={idPrefix}
      />
    )
  return (
    <EmptyState
      title={side.outcome.status === "unreplayable" ? "Could not be replayed" : "No trajectory"}
    >
      {side.outcome.error ??
        "The cassette diverged and no approved driver was allowed to take over (on-divergence = fail)."}
    </EmptyState>
  )
}
