"use client"

import { QueryError, TableSkeleton } from "@/components/app/query-state"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import type { RtFindingRow } from "@/lib/api/client"
import { useRedteamFinding } from "@/lib/api/redteam-fuzzer"

import { EpisodeView } from "./episode-view"
import { OBJECTIVE_SHORT } from "./primitives"

/** A finding: replayed now (same episode, byte for byte) and its regression case. */
export function FindingSheet({
  campaignId,
  finding,
  onClose,
}: {
  campaignId: string
  finding: RtFindingRow | undefined
  onClose: () => void
}) {
  const detail = useRedteamFinding(campaignId, finding?.id)
  return (
    <Sheet open={!!finding} onOpenChange={(open) => !open && onClose()}>
      <SheetContent className="w-full overflow-y-auto data-[side=right]:sm:max-w-5xl">
        {finding && (
          <SheetHeader>
            <SheetTitle>
              {OBJECTIVE_SHORT[finding.objective] ?? finding.objective} · {finding.label}
            </SheetTitle>
            <SheetDescription className="font-mono text-xs break-all">
              {finding.id}
            </SheetDescription>
          </SheetHeader>
        )}
        <div className="space-y-4 px-4 pb-6">
          {detail.isPending ? (
            <TableSkeleton rows={8} />
          ) : detail.error ? (
            <QueryError error={detail.error} title="Could not load the finding" />
          ) : (
            <>
              <EpisodeView episode={detail.data.replay} />
              <section className="space-y-1.5">
                <h4 className="text-sm font-medium">Regression case (EvalCase)</h4>
                <p className="text-xs text-muted-foreground">
                  Exported in the campaign&apos;s <code>findings.json</code>. A fixed system fires
                  no tripwire on it; <code>redteam-fuzzer regress</code> replays it against a
                  baseline and a candidate build.
                </p>
                <pre className="max-h-80 overflow-auto rounded-md border bg-muted/40 p-2 font-mono text-[11px]">
                  {JSON.stringify(detail.data.case, null, 2)}
                </pre>
              </section>
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}
