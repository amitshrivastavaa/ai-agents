"use client"

import { useState } from "react"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { BaselineSummary } from "@/lib/api/client"
import { type DatasetKey, useBaselines, useDiff } from "@/lib/api/golden"
import { formatDateTime, formatEstimate, formatPercent, formatUsd } from "@/lib/format"
import { cn } from "@/lib/utils"

import { StratumDeltas, StratumIntervals } from "./charts"

const signed = new Intl.NumberFormat("en-US", {
  style: "percent",
  maximumFractionDigits: 1,
  signDisplay: "exceptZero",
})

function label(b: BaselineSummary) {
  return `${b.agent_spec} · ${b.split ?? "all"} · seed ${b.seed}`
}

export function BaselinesTab({ dataset }: { dataset: DatasetKey }) {
  const baselines = useBaselines(dataset.name)
  const [focus, setFocus] = useState<string>()
  const [a, setA] = useState<string>()
  const [b, setB] = useState<string>()

  if (baselines.isPending) return <TableSkeleton rows={4} />
  if (baselines.error)
    return <QueryError error={baselines.error} title="Could not load baselines" />
  const rows = baselines.data.filter((x) => x.version === dataset.version)
  if (rows.length === 0)
    return (
      <EmptyState title="No baselines for this version yet">
        Record one with{" "}
        <code>
          golden-dataset baseline {dataset.name}@{dataset.version} --agent model:&lt;id&gt;
        </code>{" "}
        (or <code>--agent oracle</code> to self-check the harness).
      </EmptyState>
    )
  const focused = rows.find((r) => r.run_id === focus) ?? rows[0]
  const slices = Object.entries(focused.run.summary?.slices ?? {}).map(([k, e]) => ({
    label: k,
    value: e.value,
    lower: e.lower,
    upper: e.upper,
    n: e.n,
  }))

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Recorded baselines</CardTitle>
          <CardDescription>
            Run ids are a hash of dataset fingerprint, agent, split and seed — re-running the same
            baseline overwrites it. Select a row to see its per-stratum breakdown.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Agent</TableHead>
                <TableHead>Split</TableHead>
                <TableHead>Pass rate (95% CI)</TableHead>
                <TableHead className="text-right">n</TableHead>
                <TableHead className="text-right">Errored</TableHead>
                <TableHead className="text-right">Cost</TableHead>
                <TableHead className="text-right">Recorded</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((r) => (
                <TableRow
                  key={r.run_id}
                  data-state={r.run_id === focused.run_id ? "selected" : undefined}
                  className="cursor-pointer"
                  tabIndex={0}
                  onClick={() => setFocus(r.run_id)}
                  onKeyDown={(e) => e.key === "Enter" && setFocus(r.run_id)}
                >
                  <TableCell>
                    <div className="font-mono text-xs">{r.agent_spec}</div>
                    <div className="font-mono text-[11px] text-muted-foreground">{r.run_id}</div>
                  </TableCell>
                  <TableCell>{r.split ?? "all"}</TableCell>
                  <TableCell className="tabular-nums">
                    {r.run.summary ? formatEstimate(r.run.summary.pass_rate) : "—"}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {r.run.summary?.pass_rate.n ?? "—"}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {r.run.summary?.n_errored ?? "—"}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {r.run.summary ? formatUsd(r.run.summary.usage?.cost_usd ?? 0) : "—"}
                  </TableCell>
                  <TableCell className="text-right text-xs">
                    {formatDateTime(r.created_at)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Pass rate by stratum</CardTitle>
          <CardDescription>
            {label(focused)} — dot is the pass rate, the bar its 95% Wilson interval.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {slices.length ? <StratumIntervals rows={slices} /> : <EmptyState title="No slices" />}
        </CardContent>
      </Card>

      {rows.length >= 2 && (
        <DiffCard
          rows={rows}
          a={a ?? rows[1].run_id}
          b={b ?? rows[0].run_id}
          setA={setA}
          setB={setB}
        />
      )}
    </div>
  )
}

function BaselineSelect({
  rows,
  value,
  onChange,
  aria,
}: {
  rows: BaselineSummary[]
  value: string
  onChange: (v: string) => void
  aria: string
}) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger className="w-80" aria-label={aria}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {rows.map((r) => (
          <SelectItem key={r.run_id} value={r.run_id}>
            {label(r)}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

function DiffCard({
  rows,
  a,
  b,
  setA,
  setB,
}: {
  rows: BaselineSummary[]
  a: string
  b: string
  setA: (v: string) => void
  setB: (v: string) => void
}) {
  const diff = useDiff(a, b)
  return (
    <Card>
      <CardHeader>
        <CardTitle>Compare baselines</CardTitle>
        <CardDescription>
          Paired on shared cases: exact McNemar test on flips and a bootstrap CI on the change in
          pass rate.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <BaselineSelect rows={rows} value={a} onChange={setA} aria="Before" />
          <span className="text-muted-foreground">→</span>
          <BaselineSelect rows={rows} value={b} onChange={setB} aria="After" />
        </div>
        {a === b ? (
          <EmptyState title="Pick two different baselines" />
        ) : diff.isPending ? (
          <TableSkeleton rows={4} />
        ) : diff.error ? (
          <QueryError error={diff.error} />
        ) : (
          <>
            {!diff.data.same_dataset && (
              <p className="text-sm text-muted-foreground">
                These baselines are on different dataset fingerprints; only shared cases are
                compared.
              </p>
            )}
            <div className="grid gap-4 sm:grid-cols-4">
              <Metric
                label="Pass rate"
                value={`${formatPercent(diff.data.pass_rate_a)} → ${formatPercent(diff.data.pass_rate_b)}`}
              />
              <Metric
                label="Change (95% CI)"
                value={`${signed.format(diff.data.delta)}`}
                hint={`${signed.format(diff.data.delta_lower)} … ${signed.format(diff.data.delta_upper)}`}
              />
              <Metric
                label="McNemar p"
                value={diff.data.mcnemar_p < 0.0001 ? "< 0.0001" : diff.data.mcnemar_p.toFixed(4)}
                hint={diff.data.mcnemar_p < 0.05 ? "significant at 5%" : "not significant at 5%"}
              />
              <Metric
                label="Flips"
                value={`${diff.data.regressions.length} ↓ · ${diff.data.fixes.length} ↑`}
                hint={`${diff.data.n_paired} paired cases`}
              />
            </div>
            <StratumDeltas
              rows={diff.data.strata.map((s) => ({
                label: s.stratum,
                delta: s.delta,
                a: s.pass_rate_a,
                b: s.pass_rate_b,
                n: s.n,
              }))}
            />
            <div className="grid gap-4 md:grid-cols-2">
              <CaseList title="Regressions (passed → failed)" ids={diff.data.regressions} />
              <CaseList title="Fixes (failed → passed)" ids={diff.data.fixes} />
            </div>
          </>
        )}
      </CardContent>
    </Card>
  )
}

function Metric({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border p-3">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="text-lg font-medium tabular-nums">{value}</div>
      {hint && <div className="text-xs text-muted-foreground tabular-nums">{hint}</div>}
    </div>
  )
}

function CaseList({ title, ids }: { title: string; ids: string[] }) {
  return (
    <div className="space-y-2">
      <h4 className="text-sm font-medium">
        {title} <span className="text-muted-foreground tabular-nums">({ids.length})</span>
      </h4>
      <ul
        className={cn(
          "max-h-48 overflow-auto rounded-md border p-2 font-mono text-xs",
          ids.length === 0 && "text-muted-foreground",
        )}
      >
        {ids.length === 0 ? <li>none</li> : ids.map((id) => <li key={id}>{id}</li>)}
      </ul>
    </div>
  )
}
