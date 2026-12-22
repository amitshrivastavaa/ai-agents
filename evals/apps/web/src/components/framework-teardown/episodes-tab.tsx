"use client"

import { useState } from "react"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Field } from "@/components/redteam-fuzzer/fields"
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
import type { FtOverview, FtStudy } from "@/lib/api/client"
import { type EpisodeFilters, type EpisodeKey, useFtEpisodes } from "@/lib/api/framework-teardown"

import {
  armLabel,
  envLabel,
  fmtParams,
  openable,
  OUTCOME_LABEL,
  OutcomeChip,
  Pager,
  REFERENCE,
} from "./primitives"
import { TrajectorySheet } from "./trajectory-sheet"

const ALL = "all"
const LIMIT = 25

export function EpisodesTab({
  study,
  overview,
  initial,
}: {
  study: FtStudy
  overview: FtOverview
  initial?: EpisodeFilters
}) {
  const probes = overview.probes.filter((p) => (study.spec.probes ?? []).includes(p.id))
  const [filters, setFilters] = useState<EpisodeFilters>({
    probe: probes[0]?.id,
    ...initial,
    offset: 0,
    limit: LIMIT,
  })
  const [open, setOpen] = useState<EpisodeKey>()
  const page = useFtEpisodes(study.id, filters)
  const probe = probes.find((p) => p.id === filters.probe)
  const outcome = probe?.primary_outcome
  const set = (patch: Partial<EpisodeFilters>) => setFilters((f) => ({ ...f, ...patch, offset: 0 }))
  const pick = (v: string) => (v === ALL ? undefined : v)
  const outcomeLabel = outcome ? (OUTCOME_LABEL[outcome] ?? outcome) : "primary outcome"

  return (
    <Card>
      <CardHeader className="space-y-3">
        <div className="space-y-1.5">
          <CardTitle>Episodes</CardTitle>
          <CardDescription className="max-w-4xl">
            Every episode is stored with its full trajectory: each model call&apos;s exact input,
            each tool attempt, and the final state. Open one to read it or to replay it and check
            that it reproduces the same trajectory hash.
          </CardDescription>
        </div>
        <div className="flex flex-wrap items-end gap-3">
          <Field
            label="Probe"
            value={filters.probe ?? ""}
            onChange={(v) => set({ probe: v, arm: undefined, outcome: undefined })}
            width="w-56"
            options={probes.map((p) => ({ value: p.id, label: `${p.hypothesis} · ${p.title}` }))}
          />
          <Field
            label="Arm"
            value={filters.arm ?? ALL}
            onChange={(v) => set({ arm: pick(v) })}
            width="w-64"
            options={[
              { value: ALL, label: "All arms" },
              ...(probe?.arms ?? []).map((a) => ({ value: a.id, label: a.label })),
            ]}
          />
          <Field
            label="Version"
            value={filters.env ?? ALL}
            onChange={(v) => set({ env: pick(v) })}
            width="w-40"
            options={[
              { value: ALL, label: "All" },
              { value: REFERENCE, label: "reference" },
              ...(study.spec.envs ?? []).map((e) => ({ value: e, label: envLabel(e) })),
            ]}
          />
          <Field
            label="Status"
            value={filters.status ?? ALL}
            onChange={(v) => set({ status: pick(v) as EpisodeFilters["status"] })}
            width="w-40"
            options={[
              { value: ALL, label: "All" },
              { value: "ok", label: "ok" },
              { value: "not_applicable", label: "not applicable" },
              { value: "harness_error", label: "harness error" },
            ]}
          />
          {outcome && (
            <Field
              label={outcomeLabel}
              value={filters.outcome == null ? ALL : filters.outcome_value === false ? "no" : "yes"}
              onChange={(v) =>
                set(
                  v === ALL
                    ? { outcome: undefined, outcome_value: undefined }
                    : { outcome, outcome_value: v === "yes" },
                )
              }
              width="w-32"
              options={[
                { value: ALL, label: "Any" },
                { value: "yes", label: "yes" },
                { value: "no", label: "no" },
              ]}
            />
          )}
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {page.isPending ? (
          <TableSkeleton rows={8} />
        ) : page.error ? (
          <QueryError error={page.error} title="Could not load episodes" />
        ) : page.data.total === 0 ? (
          <EmptyState title="No episodes match these filters" />
        ) : (
          <>
            <div className="w-0 min-w-full overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Arm</TableHead>
                    <TableHead>Version</TableHead>
                    <TableHead>Cell</TableHead>
                    <TableHead className="text-right">Seed</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>{outcomeLabel}</TableHead>
                    <TableHead>Trajectory</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {page.data.rows.map((r) => {
                    const key: EpisodeKey = {
                      probe: r.probe,
                      arm: r.arm,
                      env: r.env,
                      seed: r.seed,
                      params: r.params,
                    }
                    return (
                      <TableRow
                        key={`${r.arm}-${r.env}-${r.seed}-${fmtParams(r.params)}`}
                        {...openable(
                          `Open episode ${r.probe} ${r.arm} ${r.env} seed ${r.seed}`,
                          () => setOpen(key),
                        )}
                      >
                        <TableCell className="max-w-64 truncate">
                          {armLabel(overview, r.probe, r.arm)}
                        </TableCell>
                        <TableCell className="whitespace-nowrap">{envLabel(r.env)}</TableCell>
                        <TableCell className="text-sm whitespace-nowrap">
                          {fmtParams(r.params)}
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs">{r.seed}</TableCell>
                        <TableCell>
                          {r.status === "ok" ? (
                            <span className="text-sm text-muted-foreground">ok</span>
                          ) : (
                            <Badge variant="outline" title={r.error ?? undefined}>
                              {r.status.replace("_", " ")}
                            </Badge>
                          )}
                        </TableCell>
                        <TableCell className="text-sm">
                          {r.status === "ok" && outcome ? (
                            <OutcomeChip value={r.score?.[outcome]} />
                          ) : (
                            "—"
                          )}
                        </TableCell>
                        <TableCell className="font-mono text-xs text-muted-foreground">
                          {r.trajectory_hash?.slice(0, 12) ?? "—"}
                        </TableCell>
                      </TableRow>
                    )
                  })}
                </TableBody>
              </Table>
            </div>
            <Pager
              offset={page.data.offset}
              limit={page.data.limit}
              total={page.data.total}
              onChange={(offset) => setFilters((f) => ({ ...f, offset }))}
            />
          </>
        )}
      </CardContent>
      <TrajectorySheet
        studyId={study.id}
        episode={open}
        overview={overview}
        onClose={() => setOpen(undefined)}
      />
    </Card>
  )
}
