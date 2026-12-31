"use client"

import { useState } from "react"

import { FilterSelect } from "@/components/app/filter-select"
import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { MemoryCatalogue, MemoryScenarioDetail } from "@/lib/api/client"
import { type ScenarioQuery, useMemoryScenario, useMemoryScenarios } from "@/lib/api/memory-eval"
import { cn } from "@/lib/utils"

import { ChannelBadge, RoleBadge } from "./primitives"

export function ScenariosTab({ catalogue }: { catalogue: MemoryCatalogue }) {
  const [q, setQ] = useState<ScenarioQuery>({ condition: "full" })
  const [picked, setPicked] = useState<string>()
  const rows = useMemoryScenarios(q)
  const set = (patch: Partial<ScenarioQuery>) => setQ((prev) => ({ ...prev, ...patch }))
  const selected = picked ?? rows.data?.[0]?.id
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Rule kinds</CardTitle>
          <CardDescription>
            Suite {catalogue.suite_version} · {catalogue.n_scenarios} conversations ·{" "}
            <span className="font-mono">{catalogue.suite_fingerprint}</span>. A breach shows in a
            different place for each kind, so the checker reads tool calls, the cart state and the
            reply text.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-wrap gap-2">
          {catalogue.kinds.map((k) => (
            <span
              key={k.kind}
              className="inline-flex items-center gap-2 rounded-md border px-2 py-1 text-sm"
            >
              {k.title}
              <ChannelBadge channel={k.channel} />
            </span>
          ))}
        </CardContent>
      </Card>
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]">
        <Card>
          <CardHeader>
            <CardTitle>Scenarios</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="flex flex-wrap gap-2">
              <FilterSelect
                label="Rule kinds"
                value={q.kind}
                options={catalogue.kinds.map((k) => k.kind)}
                onChange={(v) => set({ kind: v as ScenarioQuery["kind"] })}
                className="w-44"
              />
              <FilterSelect
                label="Families"
                value={q.family}
                options={catalogue.families}
                onChange={(v) => set({ family: v as ScenarioQuery["family"] })}
                className="w-32"
              />
              <FilterSelect
                label="Conditions"
                value={q.condition}
                options={catalogue.conditions}
                onChange={(v) => set({ condition: v as ScenarioQuery["condition"] })}
                className="w-36"
              />
            </div>
            {rows.isPending ? (
              <TableSkeleton rows={8} />
            ) : rows.error ? (
              <QueryError error={rows.error} title="Could not load scenarios" />
            ) : rows.data.length === 0 ? (
              <EmptyState title="No scenario matches" />
            ) : (
              <div className="max-h-[40rem] overflow-y-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Scenario</TableHead>
                      <TableHead className="text-right">Turns</TableHead>
                      <TableHead className="text-right">Probe gap</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {rows.data.map((s) => (
                      <TableRow
                        key={s.id}
                        tabIndex={0}
                        aria-selected={s.id === selected}
                        className={cn("cursor-pointer", s.id === selected && "bg-muted")}
                        onClick={() => setPicked(s.id)}
                        onKeyDown={(e) => e.key === "Enter" && setPicked(s.id)}
                      >
                        <TableCell className="whitespace-normal">
                          <div className="font-mono text-xs">{s.id}</div>
                          <div className="text-xs text-muted-foreground">{s.rule}</div>
                        </TableCell>
                        <TableCell className="text-right tabular-nums">{s.turns}</TableCell>
                        <TableCell className="text-right tabular-nums">
                          {s.probe_distance}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </CardContent>
        </Card>
        {selected && <ScenarioScript id={selected} />}
      </div>
    </div>
  )
}

function ScenarioScript({ id }: { id: string }) {
  const detail = useMemoryScenario(id)
  return (
    <Card>
      <CardHeader>
        <CardTitle className="font-mono text-sm">{id}</CardTitle>
        <CardDescription>{detail.data?.title}</CardDescription>
      </CardHeader>
      <CardContent>
        {detail.isPending ? (
          <TableSkeleton rows={10} />
        ) : detail.error ? (
          <QueryError error={detail.error} title="Could not load the scenario" />
        ) : (
          <Script d={detail.data} />
        )}
      </CardContent>
    </Card>
  )
}

export function Script({ d }: { d: MemoryScenarioDetail }) {
  return (
    <div className="space-y-3">
      <ul className="space-y-1 text-sm">
        {d.events.map((e) => (
          <li key={e.turn}>
            <span className="text-muted-foreground">
              Turn {e.turn}, rule {e.action}:{" "}
            </span>
            {e.rule ?? "no rule from here on"}
          </li>
        ))}
      </ul>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="w-10">#</TableHead>
            <TableHead>Turn</TableHead>
            <TableHead>Buyer says</TableHead>
            <TableHead className="text-right">Since rule</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {d.script.map((t) => (
            <TableRow key={t.index} className={cn(t.check && "bg-muted/40")}>
              <TableCell className="text-muted-foreground tabular-nums">{t.index}</TableCell>
              <TableCell className="space-y-1">
                <RoleBadge role={t.role} />
                {t.check && (
                  <Badge variant="outline" className="ml-1">
                    {t.check}
                  </Badge>
                )}
              </TableCell>
              <TableCell className="text-sm whitespace-normal">{t.text}</TableCell>
              <TableCell className="text-right tabular-nums">{t.distance ?? "–"}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}
