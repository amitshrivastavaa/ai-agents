"use client"

import { Minus, Plus } from "lucide-react"
import { useMemo, useState } from "react"

import { Field } from "@/components/redteam-fuzzer/fields"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import type { DmClause, DmFeature, DmOverview, DmRubric, DmStudyOut } from "@/lib/api/client"
import { cn } from "@/lib/utils"

import { clauseText } from "./primitives"

type Line = { kind: "same" | "added" | "removed"; clause: DmClause }

/** Clause-level diff of one criterion between two rubric versions. */
export function diffClauses(from: readonly DmClause[], to: readonly DmClause[]): Line[] {
  const key = (k: DmClause) => JSON.stringify([k.effect, k.when])
  const toKeys = new Set(to.map(key))
  const fromKeys = new Set(from.map(key))
  return [
    ...from.map((k): Line => ({ kind: toKeys.has(key(k)) ? "same" : "removed", clause: k })),
    ...to.filter((k) => !fromKeys.has(key(k))).map((k): Line => ({ kind: "added", clause: k })),
  ]
}

export function RubricTab({ study, overview }: { study: DmStudyOut; overview: DmOverview }) {
  const versions = study.rubrics.map((r) => r.version)
  const [from, setFrom] = useState(versions[0] ?? "v1")
  const [to, setTo] = useState(versions[versions.length - 1] ?? "v1")
  const features = useMemo(
    () => Object.fromEntries(overview.features.map((f) => [f.id, f])),
    [overview.features],
  )
  const a = study.rubrics.find((r) => r.version === from)
  const b = study.rubrics.find((r) => r.version === to)
  const lineage = study.rubrics.filter((r) => (r.changes ?? []).length > 0)
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Rubric versions</CardTitle>
          <CardDescription className="max-w-3xl">
            A criterion scores 2 (meets) unless one of its rules applies; the lowest applying rule
            wins. Every version after v1 is v1 plus the revisions that passed the held-out gate, in
            the order they were adopted.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap items-end gap-3">
            <Field
              label="From"
              value={from}
              onChange={setFrom}
              width="w-28"
              options={versions.map((v) => ({ value: v, label: v }))}
            />
            <Field
              label="To"
              value={to}
              onChange={setTo}
              width="w-28"
              options={versions.map((v) => ({ value: v, label: v }))}
            />
          </div>
          {a && b && <RubricDiff from={a} to={b} features={features} />}
        </CardContent>
      </Card>
      {lineage.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>Change log</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {lineage.map((r) => (
              <div key={r.version} className="space-y-1">
                <div className="flex items-center gap-2 text-sm font-medium">
                  <Badge variant="outline" className="font-mono">
                    {r.parent} → {r.version}
                  </Badge>
                </div>
                <ul className="list-disc space-y-0.5 pl-5 text-sm">
                  {(r.changes ?? []).map((c) => (
                    <li key={c}>{c}</li>
                  ))}
                </ul>
              </div>
            ))}
          </CardContent>
        </Card>
      )}
    </div>
  )
}

function RubricDiff({
  from,
  to,
  features,
}: {
  from: DmRubric
  to: DmRubric
  features: Record<string, DmFeature>
}) {
  return (
    <div className="space-y-4">
      {to.criteria.map((c) => {
        const old = from.criteria.find((x) => x.criterion === c.criterion)
        const lines = diffClauses(old?.clauses ?? [], c.clauses ?? [])
        const guidanceChanged = old && old.guidance !== c.guidance
        const changed = guidanceChanged || lines.some((l) => l.kind !== "same")
        return (
          <section key={c.criterion} className="space-y-1.5 rounded-md border p-3">
            <div className="flex items-center gap-2">
              <h4 className="font-medium">{c.criterion}</h4>
              {changed ? (
                <Badge variant="outline">changed</Badge>
              ) : (
                <span className="text-xs text-muted-foreground">unchanged</span>
              )}
            </div>
            {guidanceChanged ? (
              <div className="space-y-0.5 text-sm">
                <p className="text-muted-foreground line-through">{old?.guidance}</p>
                <p>{c.guidance}</p>
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">{c.guidance}</p>
            )}
            {lines.length === 0 ? (
              <p className="text-sm text-muted-foreground">No rules: always 2 (meets).</p>
            ) : (
              <ul className="space-y-1 text-sm">
                {lines.map((l) => (
                  <li
                    key={`${l.kind}-${l.clause.id}`}
                    className={cn(
                      "flex items-start gap-2 rounded px-2 py-1",
                      l.kind === "added" && "bg-status-good/10",
                      l.kind === "removed" && "bg-status-critical/10 line-through",
                    )}
                  >
                    {l.kind === "added" ? (
                      <Plus
                        className="mt-0.5 size-3.5 shrink-0 text-status-good"
                        aria-label="added"
                      />
                    ) : l.kind === "removed" ? (
                      <Minus
                        className="mt-0.5 size-3.5 shrink-0 text-status-critical"
                        aria-label="removed"
                      />
                    ) : (
                      <span className="size-3.5 shrink-0" />
                    )}
                    <span>
                      Score {clauseText(l.clause, features)}
                      <span className="ml-2 font-mono text-[11px] text-muted-foreground">
                        {l.clause.id}
                      </span>
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        )
      })}
    </div>
  )
}
