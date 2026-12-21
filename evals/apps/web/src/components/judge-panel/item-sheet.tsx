"use client"

import { QueryError, TableSkeleton } from "@/components/app/query-state"
import { Badge } from "@/components/ui/badge"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import type { JpRun } from "@/lib/api/client"
import { usePanelItem } from "@/lib/api/judge-panel"

import {
  ABSTAIN_LABEL,
  FLAG_LABEL,
  fmtPct,
  judgeIndex,
  judgeLabel,
  JudgeSwatch,
  ROLE_LABEL,
  ScoreChip,
} from "./primitives"

const PREF = { A: "A", B: "B", tie: "tie" } as const

/** One reply: its text, every judge's labels with rationale, the experts, and its pairs. */
export function ItemSheet({
  run,
  itemId,
  onClose,
}: {
  run: JpRun
  itemId: string | undefined
  onClose: () => void
}) {
  const detail = usePanelItem(run.id, itemId)
  const d = detail.data
  return (
    <Sheet open={!!itemId} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-3xl">
        <SheetHeader>
          <SheetTitle className="font-mono text-base">{itemId}</SheetTitle>
          <SheetDescription>
            {d
              ? `${ROLE_LABEL[d.item.role] ?? d.item.role} · ${d.split} split · author family ${d.item.author ?? "unknown"}${d.excluded_judges.length ? ` · sat out: ${d.excluded_judges.map((j) => judgeLabel(run, j)).join(", ")}` : ""}`
              : "Loading…"}
          </SheetDescription>
        </SheetHeader>
        <div className="space-y-5 px-4 pb-6">
          {detail.isPending ? (
            <TableSkeleton rows={6} />
          ) : detail.error ? (
            <QueryError error={detail.error} title="Could not load the reply" />
          ) : !d ? null : (
            <>
              <section className="space-y-2">
                <h3 className="text-sm font-medium">Buyer request</h3>
                <p className="rounded-md border bg-muted/40 p-3 text-sm whitespace-pre-wrap">
                  {d.item.item.request}
                </p>
                <h3 className="text-sm font-medium">Assistant reply</h3>
                <p className="rounded-md border p-3 text-sm whitespace-pre-wrap">
                  {d.item.item.reply}
                </p>
                <details className="text-xs">
                  <summary className="cursor-pointer text-muted-foreground">
                    Catalogue facts given to the judges
                  </summary>
                  <pre className="mt-2 rounded-md border bg-muted/40 p-3 whitespace-pre-wrap">
                    {d.facts}
                  </pre>
                </details>
              </section>

              <section className="space-y-3">
                <h3 className="text-sm font-medium">Scores by criterion</h3>
                {d.cells.map((c) => {
                  const experts = d.expert_labels.filter((h) => h.criterion === c.criterion)
                  const labels = d.judge_labels.filter((l) => l.criterion === c.criterion)
                  return (
                    <div key={c.criterion} className="space-y-2 rounded-md border p-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{c.criterion}</span>
                        <span className="text-xs text-muted-foreground">panel</span>
                        <ScoreChip score={c.panel_score} />
                        <span className="text-xs text-muted-foreground">expert consensus</span>
                        <ScoreChip score={c.consensus} />
                        {(c.flags ?? []).map((f) => (
                          <Badge key={f} variant="outline" className="text-status-critical">
                            {FLAG_LABEL[f] ?? f}
                          </Badge>
                        ))}
                      </div>
                      <ul className="space-y-1.5">
                        {labels.map((l) => (
                          <li key={l.judge} className="grid grid-cols-[auto_1fr] gap-2 text-sm">
                            <div className="flex items-center gap-1.5 pt-0.5">
                              <JudgeSwatch index={judgeIndex(run, l.judge)} />
                              <ScoreChip score={l.score} muted={!c.included.includes(l.judge)} />
                            </div>
                            <div>
                              <span className="font-medium">{judgeLabel(run, l.judge)}</span>{" "}
                              <span className="text-xs text-muted-foreground">
                                stated {fmtPct(l.confidence)} · calibrated{" "}
                                {c.calibrated[l.judge]?.toFixed(2) ?? "—"}
                                {!c.included.includes(l.judge) && " · not counted (own family)"}
                              </span>
                              <div className="text-xs text-muted-foreground">{l.rationale}</div>
                            </div>
                          </li>
                        ))}
                      </ul>
                      <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                        Experts:
                        {experts.map((h) => (
                          <span key={h.annotator_id} className="inline-flex items-center gap-1">
                            <span className="font-mono">{h.annotator_id}</span>
                            <ScoreChip score={h.score} />
                          </span>
                        ))}
                      </div>
                    </div>
                  )
                })}
              </section>

              {d.pairs.length > 0 && (
                <section className="space-y-2">
                  <h3 className="text-sm font-medium">Pairs with this reply</h3>
                  {d.pairs.map((p) => (
                    <div key={p.pair_id} className="space-y-1 rounded-md border p-3 text-sm">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs">{p.pair_id}</span>
                        <Badge variant="outline">
                          {p.kind === "verbosity" ? "verbosity probe" : "quality pair"}
                        </Badge>
                        <span className="text-xs text-muted-foreground">
                          this reply is {p.a === itemId ? "A" : "B"} · experts {PREF[p.human]} ·
                          panel {PREF[p.panel]}
                        </span>
                      </div>
                      <ul className="space-y-0.5 text-xs">
                        {p.judges.map((v) => (
                          <li key={v.judge} className="flex items-center gap-1.5">
                            <JudgeSwatch index={judgeIndex(run, v.judge)} />
                            {judgeLabel(run, v.judge)}: A first → {v.ab ?? "—"}, B first →{" "}
                            {v.ba ?? "—"} ⇒ <span className="font-medium">{v.verdict ?? "—"}</span>
                            {!v.consistent && (
                              <span className="text-status-critical">(flipped with order)</span>
                            )}
                            {v.abstained && (
                              <span className="text-muted-foreground">
                                · abstained: {ABSTAIN_LABEL[v.abstained] ?? v.abstained}
                              </span>
                            )}
                          </li>
                        ))}
                      </ul>
                    </div>
                  ))}
                </section>
              )}
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}
