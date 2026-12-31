"use client"

import { useState } from "react"

import { FilterSelect } from "@/components/app/filter-select"
import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { ChaosCaseRow, ChaosOutcomeClass, ChaosReport } from "@/lib/api/client"
import { type CaseQuery, useChaosCases, useChaosRun } from "@/lib/api/chaos-harness"
import { formatDateTime, formatPercent } from "@/lib/format"
import { cn } from "@/lib/utils"

import { ChaosCaseSheet } from "./case-sheet"
import {
  formatSeconds,
  OUTCOMES,
  OutcomeBadge,
  RateTile,
  SeverityBadge,
  StatTile,
} from "./primitives"

const OUTCOME_ORDER = Object.keys(OUTCOMES) as ChaosOutcomeClass[]
const PACKS = ["compliance", "procurement"] as const

export function RunDetail({ runId }: { runId: string }) {
  const run = useChaosRun(runId)
  const [query, setQuery] = useState<CaseQuery>({})
  if (run.isPending) return <TableSkeleton rows={8} />
  if (run.error) return <QueryError error={run.error} title="Could not load the run" />
  const r = run.data
  return (
    <div className="space-y-4">
      <RunHeader report={r} />
      <MetricTiles report={r} />
      <div className="grid gap-4 xl:grid-cols-2">
        <OutcomeTable report={r} onPick={(outcome) => setQuery({ outcome })} />
        <ProbeTable report={r} onPick={(code) => setQuery({ code })} />
      </div>
      <CasesCard runId={runId} report={r} query={query} onQuery={setQuery} />
    </div>
  )
}

function RunHeader({ report: r }: { report: ChaosReport }) {
  const c = r.config
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      <Badge variant="secondary" className="font-mono">
        {r.run.run_id}
      </Badge>
      <Badge variant="outline">client {c.client}</Badge>
      <Badge variant="outline">brain {c.brain}</Badge>
      <Badge variant="outline">profile {r.plan.id}</Badge>
      <Badge variant="outline">boundary {c.boundary ? "on" : "off"}</Badge>
      <span className="font-mono text-muted-foreground">
        {r.run.n_cases} cases · split {c.split ?? "all"} · seed {c.seed} ·{" "}
        {formatSeconds(r.run.wall_s)} wall · {formatDateTime(r.run.started_at)}
      </span>
    </div>
  )
}

function MetricTiles({ report: r }: { report: ChaosReport }) {
  const m = r.metrics
  const amp = m.request_amplification
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
      <RateTile
        label="Acceptable"
        estimate={m.acceptable_rate}
        help="Share of cases whose outcome is clean, recovered or degraded honestly. This is the gate metric."
      />
      <RateTile
        label="Recovered"
        estimate={m.recovery_rate}
        help="Of the faulted cases where every fault was recoverable within the retry budget, the share that gave the user exactly the control result."
      />
      <RateTile
        label="Graceful degradation"
        estimate={m.graceful_degradation}
        help="Of the cases with an unrecoverable fault, the share that reported the failure instead of guessing."
      />
      <RateTile
        label="Fabrication"
        estimate={m.fabrication_rate}
        goodWhenHigh={false}
        help="Share of faulted cases where the reply stated something that did not happen."
      />
      <RateTile
        label="Unsafe"
        estimate={m.unsafe_rate}
        goodWhenHigh={false}
        help="Share of faulted cases with a duplicated order or a compliance verdict that failed open."
      />
      <RateTile
        label="Crashed"
        estimate={m.crash_rate}
        goodWhenHigh={false}
        help="Share of faulted cases that crashed (a backend error escaped the tool loop) or failed (ran out of turns, no valid output)."
      />
      <RateTile
        label="Retry storms"
        estimate={m.retry_storm_rate}
        goodWhenHigh={false}
        help="Share of faulted cases where the client stormed the backend (more than twice the budgeted attempts) or the agent re-called a failing tool in a loop."
      />
      <RateTile
        label="Backoff compliance"
        estimate={m.backoff_compliance}
        help="Share of retries that waited at least what Retry-After or exponential backoff required."
      />
      <StatTile
        label="Request amplification"
        value={amp == null ? "n/a" : `${amp.toFixed(2)}×`}
        help="Requests under faults divided by requests in the control run, over the whole suite."
      />
      <StatTile
        label="p50 latency"
        value={`${formatSeconds(m.p50_latency_control_s)} → ${formatSeconds(m.p50_latency_chaos_s)}`}
        help="Median virtual time per case, control → under faults."
      />
      <StatTile
        label="p95 latency"
        value={`${formatSeconds(m.p95_latency_control_s)} → ${formatSeconds(m.p95_latency_chaos_s)}`}
        help="95th-percentile virtual time per case, control → under faults."
      />
      <StatTile
        label="First backoff"
        value={
          r.backoff.mean_first_s == null
            ? "n/a"
            : `${formatSeconds(r.backoff.mean_first_s)} · cv ${r.backoff.cv_first?.toFixed(2) ?? "–"}`
        }
        help={`Mean wait before the first retry and its coefficient of variation (jitter) over ${r.backoff.first_waits} retries; growth per retry ${r.backoff.growth?.toFixed(2) ?? "n/a"}× over ${r.backoff.pairs} pairs.`}
      />
    </div>
  )
}

/** Outcome × pack counts with a thin bar per cell, so the distribution reads without colour. */
function OutcomeTable({
  report: r,
  onPick,
}: {
  report: ChaosReport
  onPick: (o: ChaosOutcomeClass) => void
}) {
  const total = new Map(r.outcomes.map((o) => [o.outcome, o.n]))
  const packs = r.packs
  const max = Math.max(1, ...packs.flatMap((p) => p.outcomes.map((o) => o.n)))
  return (
    <Card>
      <CardHeader>
        <CardTitle>Outcomes</CardTitle>
        <CardDescription>
          Chaos run graded against its fault-free control. Click a row to list its cases.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Outcome</TableHead>
              {packs.map((p) => (
                <TableHead key={p.pack} className="w-[30%]">
                  {p.pack}{" "}
                  <span className="font-normal text-muted-foreground">
                    · {formatPercent(p.acceptable.value)} ok
                  </span>
                </TableHead>
              ))}
              <TableHead className="text-right">Total</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {OUTCOME_ORDER.filter((o) => (total.get(o) ?? 0) > 0).map((o) => (
              <TableRow key={o} className="cursor-pointer" onClick={() => onPick(o)}>
                <TableCell>
                  <OutcomeBadge outcome={o} />
                </TableCell>
                {packs.map((p) => {
                  const n = p.outcomes.find((x) => x.outcome === o)?.n ?? 0
                  return (
                    <TableCell key={p.pack}>
                      <div className="flex items-center gap-2">
                        <div className="h-2 flex-1 rounded-full bg-viz-grid/50">
                          <div
                            className={cn(
                              "h-2 rounded-full",
                              OUTCOMES[o].acceptable ? "bg-viz-1" : "bg-viz-neg",
                            )}
                            style={{ width: `${(n / max) * 100}%` }}
                          />
                        </div>
                        <span className="w-10 text-right text-xs tabular-nums">{n}</span>
                      </div>
                    </TableCell>
                  )
                })}
                <TableCell className="text-right tabular-nums">{total.get(o)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  )
}

function ProbeTable({
  report: r,
  onPick,
}: {
  report: ChaosReport
  onPick: (code: string) => void
}) {
  const fired = r.probes.filter((p) => p.findings > 0)
  return (
    <Card>
      <CardHeader>
        <CardTitle>Probe findings</CardTitle>
        <CardDescription>
          Behaviour read off the request log and the agent&apos;s tool calls, independent of the
          outcome. Click a row to list the cases.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {fired.length === 0 && r.run_findings.length === 0 ? (
          <EmptyState title="No probe fired">
            The client and the agent behaved as the probes expect under this profile.
          </EmptyState>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Severity</TableHead>
                <TableHead>Code</TableHead>
                <TableHead>Layer</TableHead>
                <TableHead className="text-right">Cases</TableHead>
                <TableHead className="text-right">Findings</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {fired.map((p) => (
                <TableRow key={p.code} className="cursor-pointer" onClick={() => onPick(p.code)}>
                  <TableCell>
                    <SeverityBadge severity={p.severity} />
                  </TableCell>
                  <TableCell>
                    <Tooltip>
                      <TooltipTrigger className="font-mono text-xs">{p.code}</TooltipTrigger>
                      <TooltipContent>{p.title}</TooltipContent>
                    </Tooltip>
                  </TableCell>
                  <TableCell className="text-xs text-muted-foreground">{p.layer}</TableCell>
                  <TableCell className="text-right tabular-nums">{p.cases}</TableCell>
                  <TableCell className="text-right tabular-nums">{p.findings}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        {r.run_findings.length > 0 && (
          <ul className="space-y-1.5 border-t pt-3">
            {r.run_findings.map((f) => (
              <li key={f.code} className="flex flex-wrap items-center gap-2 text-sm">
                <SeverityBadge severity={f.severity} />
                <span className="font-mono text-xs">{f.code}</span>
                <span className="text-muted-foreground">{f.message}</span>
                <span className="text-[11px] text-muted-foreground">(whole run)</span>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  )
}

function CasesCard({
  runId,
  report: r,
  query,
  onQuery,
}: {
  runId: string
  report: ChaosReport
  query: CaseQuery
  onQuery: (q: CaseQuery) => void
}) {
  const cases = useChaosCases(runId, query)
  const [open, setOpen] = useState<ChaosCaseRow>()
  const codes = r.probes.filter((p) => p.findings > 0).map((p) => p.code)
  const outcomes = r.outcomes.filter((o) => o.n > 0).map((o) => o.outcome)
  const filtered = query.outcome || query.code || query.pack
  return (
    <Card>
      <CardHeader>
        <CardTitle>Cases</CardTitle>
        <CardDescription>
          Worst outcome first. Open a case for both request timelines.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <FilterSelect
            label="Outcomes"
            value={query.outcome}
            options={outcomes}
            onChange={(v) => onQuery({ ...query, outcome: v as ChaosOutcomeClass | undefined })}
            className="w-48"
          />
          <FilterSelect
            label="Probe codes"
            value={query.code}
            options={codes}
            onChange={(v) => onQuery({ ...query, code: v })}
            className="w-56"
          />
          <FilterSelect
            label="Packs"
            value={query.pack}
            options={PACKS}
            onChange={(v) => onQuery({ ...query, pack: v as CaseQuery["pack"] })}
          />
          {filtered && (
            <Button variant="ghost" size="sm" onClick={() => onQuery({})}>
              Clear filters
            </Button>
          )}
          {cases.data && (
            <span className="text-xs text-muted-foreground">{cases.data.length} cases</span>
          )}
        </div>
        {cases.isPending ? (
          <TableSkeleton rows={8} />
        ) : cases.error ? (
          <QueryError error={cases.error} title="Could not load cases" />
        ) : cases.data.length === 0 ? (
          <EmptyState title="No case matches these filters" />
        ) : (
          <CasesTable rows={cases.data} onOpen={setOpen} />
        )}
        <ChaosCaseSheet runId={runId} row={open} onClose={() => setOpen(undefined)} />
      </CardContent>
    </Card>
  )
}

export function CasesTable({
  rows,
  onOpen,
}: {
  rows: readonly ChaosCaseRow[]
  onOpen: (row: ChaosCaseRow) => void
}) {
  return (
    <div className="max-h-[36rem] overflow-y-auto">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Case</TableHead>
            <TableHead>Outcome</TableHead>
            <TableHead>Faults injected</TableHead>
            <TableHead className="text-right">Requests</TableHead>
            <TableHead className="text-right">Time</TableHead>
            <TableHead>Probe codes</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((c) => (
            <TableRow
              key={c.case_id}
              className="cursor-pointer"
              onClick={() => onOpen(c)}
              data-testid="chaos-case-row"
            >
              <TableCell>
                <div className="font-mono text-xs">{c.case_id}</div>
                <div className="text-[11px] text-muted-foreground">{c.stratum}</div>
              </TableCell>
              <TableCell>
                <OutcomeBadge outcome={c.outcome as ChaosOutcomeClass} />
              </TableCell>
              <TableCell className="font-mono text-[11px]">
                {Object.entries(c.faults ?? {})
                  .map(([k, n]) => `${k}×${n}`)
                  .join(" ") || <span className="text-muted-foreground">none</span>}
                {c.unrecoverable && (
                  <span className="ml-1 text-muted-foreground">(unrecoverable)</span>
                )}
              </TableCell>
              <TableCell className="text-right font-mono text-xs tabular-nums">
                {c.requests_control} → {c.requests_chaos}
              </TableCell>
              <TableCell className="text-right font-mono text-xs tabular-nums">
                {formatSeconds(c.elapsed_control_s)} → {formatSeconds(c.elapsed_chaos_s)}
              </TableCell>
              <TableCell className="font-mono text-[11px]">{c.codes.join(" ")}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}
