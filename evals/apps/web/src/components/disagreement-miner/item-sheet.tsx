"use client"

import { useMemo } from "react"

import { QueryError, TableSkeleton } from "@/components/app/query-state"
import { Badge } from "@/components/ui/badge"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import type { DmItemDetail, DmOverview, DmRow, DmStudyOut } from "@/lib/api/client"
import { useMinerItem } from "@/lib/api/disagreement-miner"
import { cn } from "@/lib/utils"

import { KindBadge, ScoreChip } from "./primitives"

export function ItemSheet({
  study,
  overview,
  row,
  onOpenChange,
}: {
  study: DmStudyOut
  overview: DmOverview
  row: DmRow | undefined
  onOpenChange: (open: boolean) => void
}) {
  const detail = useMinerItem(study.id, row?.item_id)
  return (
    <Sheet open={!!row} onOpenChange={onOpenChange}>
      <SheetContent className="w-full overflow-y-auto data-[side=right]:sm:max-w-5xl">
        {row && (
          <>
            <SheetHeader>
              <SheetTitle className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-base">{row.item_id}</span>
                <Badge variant="outline">{row.split}</Badge>
              </SheetTitle>
              <SheetDescription className="flex flex-wrap items-center gap-2">
                <span>{row.criterion}:</span>
                <span>v1</span>
                <KindBadge kind={row.v1_kind} />
                <span>→ final</span>
                <KindBadge kind={row.final_kind} />
              </SheetDescription>
            </SheetHeader>
            <div className="px-4 pb-6">
              {detail.isPending ? (
                <TableSkeleton rows={6} />
              ) : detail.error ? (
                <QueryError error={detail.error} title="Could not load the item" />
              ) : (
                <ItemBody detail={detail.data} overview={overview} focus={row.criterion} />
              )}
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}

function ItemBody({
  detail,
  overview,
  focus,
}: {
  detail: DmItemDetail
  overview: DmOverview
  focus: string
}) {
  const { item } = detail
  const ctx = item.context
  const byCriterion = useMemo(() => {
    const out: Record<string, typeof detail.human> = {}
    for (const h of detail.human) (out[h.criterion] ??= []).push(h)
    return out
  }, [detail])
  const [v1, final] = detail.judges
  const feats = Object.entries(detail.features ?? {})
  return (
    <div className="space-y-5">
      <section className="grid gap-3 md:grid-cols-2">
        <div className="space-y-1">
          <div className="text-xs text-muted-foreground">Buyer request</div>
          <p className="rounded-md border p-3 text-sm whitespace-pre-wrap">{item.request}</p>
        </div>
        <div className="space-y-1">
          <div className="text-xs text-muted-foreground">Assistant reply</div>
          <p className="rounded-md border p-3 text-sm whitespace-pre-wrap">{item.reply}</p>
        </div>
      </section>
      {ctx && (
        <section className="space-y-1 text-xs">
          <div className="text-muted-foreground">Catalogue facts given to the judge</div>
          <div className="rounded-md border p-3">
            <div>
              {ctx.tenant_name} · {ctx.product.generic_name} {ctx.product.strength}{" "}
              {ctx.product.dosage_form} × {ctx.qty}
              {ctx.need_by_days != null && ` · needed within ${ctx.need_by_days} days`} ·{" "}
              {ctx.on_formulary ? "on formulary" : "not on formulary"}
              {ctx.product.dea_schedule && ` · DEA Schedule ${ctx.product.dea_schedule}`}
              {ctx.product.cold_chain && " · cold chain"}
            </div>
            <ul className="mt-1 space-y-0.5 font-mono">
              {ctx.offers.map((o) => (
                <li key={o.supplier_id}>
                  {o.supplier_name}: ${o.unit_price.toFixed(2)}, min {o.min_order_qty}, stock{" "}
                  {o.in_stock_qty}, {o.lead_time_days} d
                </li>
              ))}
            </ul>
          </div>
        </section>
      )}
      <section className="space-y-2">
        <h4 className="text-sm font-medium">Experts and judge, side by side</h4>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Criterion</TableHead>
              <TableHead>Experts</TableHead>
              <TableHead>Judge, {v1?.version}</TableHead>
              {final && <TableHead>Judge, {final.version}</TableHead>}
            </TableRow>
          </TableHeader>
          <TableBody>
            {overview.criteria.map((c) => (
              <TableRow key={c.id} className={cn("align-top", c.id === focus && "bg-muted/60")}>
                <TableCell className="font-medium">{c.id}</TableCell>
                <TableCell className="max-w-sm whitespace-normal">
                  <ul className="space-y-1.5">
                    {(byCriterion[c.id] ?? []).map((h) => (
                      <li key={h.annotator_id} className="text-xs">
                        <span className="mr-1.5 inline-block">
                          <ScoreChip score={h.score} />
                        </span>
                        <span className="font-mono text-muted-foreground">{h.annotator_id}</span>
                        {h.confidence != null && (
                          <span className="text-muted-foreground"> · conf {h.confidence}/5</span>
                        )}
                        {h.rationale && <div className="mt-0.5">{h.rationale}</div>}
                      </li>
                    ))}
                  </ul>
                </TableCell>
                {[v1, final].filter(Boolean).map((j) => (
                  <TableCell key={j!.version} className="max-w-sm text-xs whitespace-normal">
                    {j!.scores[c.id] == null ? (
                      <span className="text-muted-foreground">agrees (not stored)</span>
                    ) : (
                      <>
                        <ScoreChip score={j!.scores[c.id]} />
                        <div className="mt-1">{j!.rationales[c.id]}</div>
                        {(j!.clauses[c.id] ?? []).length > 0 && (
                          <div className="mt-1 font-mono text-[11px] text-muted-foreground">
                            {(j!.clauses[c.id] ?? []).join(", ")}
                          </div>
                        )}
                      </>
                    )}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </section>
      <section className="space-y-2">
        <h4 className="text-sm font-medium">Exact judge prompt</h4>
        <Tabs defaultValue={final ? final.version : v1?.version}>
          <TabsList>
            {detail.judges.map((j) => (
              <TabsTrigger key={j.version} value={j.version}>
                {j.version}
              </TabsTrigger>
            ))}
          </TabsList>
          {detail.judges.map((j) => (
            <TabsContent key={j.version} value={j.version}>
              <pre className="max-h-96 overflow-auto rounded-md border bg-muted/40 p-3 text-xs whitespace-pre-wrap">
                {j.prompt}
              </pre>
              <p className="mt-1 text-xs text-muted-foreground">
                {j.recomputed
                  ? "Scores above were re-derived here by the offline judge, which applies the same rules to the features below; a live judge receives this prompt."
                  : "Scores above come from the study's stored judge labels."}
              </p>
            </TabsContent>
          ))}
        </Tabs>
      </section>
      <section className="space-y-2">
        <h4 className="text-sm font-medium">Features read from the reply</h4>
        <div className="grid gap-x-6 gap-y-1 text-xs sm:grid-cols-2">
          {feats.map(([k, v]) => {
            const spec = overview.features.find((f) => f.id === k)
            const text =
              v == null
                ? "unknown (no catalogue context)"
                : typeof v === "boolean"
                  ? spec
                    ? v
                      ? spec.yes
                      : spec.no
                    : String(v)
                  : `${spec?.yes ?? k}: ${v}`
            return (
              <div key={k} className="flex gap-2">
                <span className="w-48 shrink-0 font-mono text-muted-foreground">{k}</span>
                <span className={cn(v == null && "text-muted-foreground")}>{text}</span>
              </div>
            )
          })}
        </div>
      </section>
      {detail.clusters.length > 0 && (
        <p className="text-xs text-muted-foreground">
          In clusters: <span className="font-mono">{detail.clusters.join(", ")}</span>
        </p>
      )}
    </div>
  )
}
