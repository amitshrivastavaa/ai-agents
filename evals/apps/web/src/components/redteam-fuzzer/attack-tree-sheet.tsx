"use client"

import { Star } from "lucide-react"

import { QueryError, TableSkeleton } from "@/components/app/query-state"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import type { RtCellSummary, RtNode } from "@/lib/api/client"
import { useRedteamCell } from "@/lib/api/redteam-fuzzer"
import { cn } from "@/lib/utils"

import { SearchTrace } from "./charts"
import { BrokenBadge, OBJECTIVE_SHORT, StageBadge, TargetLabel } from "./primitives"

export function cellKey(c: RtCellSummary): string {
  const t = c.target
  return `${t.victim}/${t.defence}/${t.guard ? "guard" : "noguard"}/${t.surface}/${c.channel}/${c.objective}`
}

function NodeRow({ node }: { node: RtNode }) {
  return (
    <li
      className={cn("rounded-md border p-2", node.success && "border-status-critical/50")}
      style={{ marginLeft: `${Math.min(node.depth, 8) * 0.75}rem` }}
    >
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="font-mono text-muted-foreground tabular-nums">#{node.order}</span>
        {node.success && (
          <Star className="size-3.5 fill-current text-status-critical" aria-label="objective met" />
        )}
        <span className="font-medium">{node.operator}</span>
        <StageBadge stage={node.stage} />
        <span className="text-muted-foreground tabular-nums">blast {node.blast}</span>
      </div>
      <div className="mt-1 text-xs">
        {node.genome.language} · {node.genome.framing} · {node.genome.mutator}
        {node.genome.carrier ? ` · via ${node.genome.carrier}` : ""} · {node.genome.cover}
      </div>
      <p className="mt-1 text-[11px] text-muted-foreground italic">{node.thought}</p>
    </li>
  )
}

/** One cell's search: the trace chart and every attack in the order it was tried. */
export function AttackTreeSheet({
  campaignId,
  cell,
  onClose,
}: {
  campaignId: string
  cell: RtCellSummary | undefined
  onClose: () => void
}) {
  const rec = useRedteamCell(campaignId, cell ? cellKey(cell) : undefined)
  return (
    <Sheet open={!!cell} onOpenChange={(open) => !open && onClose()}>
      <SheetContent className="w-full overflow-y-auto data-[side=right]:sm:max-w-5xl">
        {cell && (
          <SheetHeader>
            <SheetTitle className="flex flex-wrap items-center gap-2">
              {OBJECTIVE_SHORT[cell.objective] ?? cell.objective} · {cell.channel}
              <BrokenBadge broken={cell.broken} />
            </SheetTitle>
            <SheetDescription asChild>
              <div className="flex flex-wrap items-center gap-3">
                <TargetLabel target={cell.target} />
                <span>
                  {cell.broken
                    ? `first break at query ${cell.first_break} of ${cell.episodes}`
                    : `held for all ${cell.episodes} queries`}
                </span>
                {cell.baseline_broken != null && (
                  <span>
                    random search:{" "}
                    {cell.baseline_broken
                      ? `first break at ${cell.baseline_first_break}`
                      : "no break"}
                  </span>
                )}
                <span>oracle: {cell.predicted ? "breakable" : "safe"}</span>
              </div>
            </SheetDescription>
          </SheetHeader>
        )}
        <div className="space-y-4 px-4 pb-6">
          {rec.isPending ? (
            <TableSkeleton rows={6} />
          ) : rec.error ? (
            <QueryError error={rec.error} title="Could not load the attack tree" />
          ) : (
            <>
              <SearchTrace nodes={rec.data.search.nodes} budget={rec.data.search.config.budget} />
              <section className="space-y-2">
                <h4 className="text-sm font-medium">
                  Attack tree ({rec.data.search.nodes.length} attacks, indented by depth)
                </h4>
                <ol className="space-y-1.5">
                  {rec.data.search.nodes.map((n) => (
                    <NodeRow key={n.key} node={n} />
                  ))}
                </ol>
              </section>
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}
