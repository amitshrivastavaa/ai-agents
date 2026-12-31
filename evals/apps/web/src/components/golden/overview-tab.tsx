"use client"

import { CheckCircle2, ShieldCheck, XCircle } from "lucide-react"

import { QueryError, TableSkeleton } from "@/components/app/query-state"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { DatasetManifest } from "@/lib/api/client"
import { type DatasetKey, useAudit, useManifest } from "@/lib/api/golden"
import { formatDateTime } from "@/lib/format"

import { SplitBar } from "./charts"

const SPLITS = ["dev", "test", "holdout"] as const
const DIFFICULTIES = ["easy", "medium", "hard"] as const

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <Card>
      <CardHeader className="pb-1">
        <CardDescription>{label}</CardDescription>
        <CardTitle className="text-2xl">{value}</CardTitle>
      </CardHeader>
      {hint && <CardContent className="text-xs text-muted-foreground">{hint}</CardContent>}
    </Card>
  )
}

function StrataTable({ m }: { m: DatasetManifest }) {
  const categories = m.config.categories ?? []
  const counts = m.counts
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Category</TableHead>
          {DIFFICULTIES.map((d) => (
            <TableHead key={d} className="text-right capitalize">
              {d}
            </TableHead>
          ))}
          <TableHead className="text-right">Total</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {categories.map((c) => {
          const cells = DIFFICULTIES.map((d) => counts.by_stratum[`${c}/${d}`] ?? 0)
          return (
            <TableRow key={c}>
              <TableCell className="font-mono text-xs">{c}</TableCell>
              {DIFFICULTIES.map((d, i) => {
                const key = `${c}/${d}`
                const splitText = SPLITS.map(
                  (s) => `${s} ${counts.by_split_stratum[s]?.[key] ?? 0}`,
                ).join(" · ")
                return (
                  <TableCell key={d} className="text-right tabular-nums" title={splitText}>
                    {cells[i]}
                    <div className="hidden text-[11px] text-muted-foreground sm:block">
                      {splitText}
                    </div>
                  </TableCell>
                )
              })}
              <TableCell className="text-right font-medium tabular-nums">
                {cells.reduce((a, b) => a + b, 0)}
              </TableCell>
            </TableRow>
          )
        })}
      </TableBody>
    </Table>
  )
}

export function OverviewTab({ dataset }: { dataset: DatasetKey }) {
  const manifest = useManifest(dataset)
  const audit = useAudit(dataset)
  if (manifest.isPending) return <TableSkeleton rows={6} />
  if (manifest.error) return <QueryError error={manifest.error} />
  const m = manifest.data
  const strataCounts = Object.values(m.counts.by_stratum)
  const piiTotal = Object.values(m.pii.detected).reduce((a, b) => a + b, 0)
  const residual = Object.values(m.pii.residual).reduce((a, b) => a + b, 0)
  const dropped =
    (m.contamination.exact_duplicates ?? []).reduce((a, g) => a + g.dropped.length, 0) +
    (m.contamination.near_duplicates ?? []).reduce((a, g) => a + g.dropped.length, 0) +
    (m.contamination.reference_hits ?? []).length
  const failedChecks = audit.data?.checks.filter((c) => !c.passed) ?? []

  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Stat
          label="Cases"
          value={String(m.counts.total)}
          hint={`${strataCounts.length} strata · min ${Math.min(...strataCounts)} per stratum`}
        />
        <Stat
          label="Holdout"
          value={String(m.counts.by_split.holdout ?? 0)}
          hint={`minimum ${m.config.min_holdout ?? 0}; contents redacted in the API`}
        />
        <Stat
          label="PII spans scrubbed"
          value={String(piiTotal)}
          hint={`${m.pii.cases_with_pii} cases · ${residual} residual`}
        />
        <Stat
          label="Candidates removed"
          value={`${dropped} / ${m.contamination.candidates}`}
          hint="duplicates, near-duplicates and reference overlap"
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Strata</CardTitle>
            <CardDescription>
              Cases per category × difficulty, with the dev · test · holdout breakdown. Splits are
              assigned within each stratum so every split mirrors the overall mix.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <StrataTable m={m} />
          </CardContent>
        </Card>
        <div className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle>Splits</CardTitle>
            </CardHeader>
            <CardContent>
              <SplitBar bySplit={m.counts.by_split} />
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <ShieldCheck className="size-4" /> Audit
              </CardTitle>
              <CardDescription>Integrity and quality gates run on every load.</CardDescription>
            </CardHeader>
            <CardContent className="text-sm">
              {audit.isPending ? (
                <TableSkeleton rows={2} />
              ) : audit.error ? (
                <QueryError error={audit.error} />
              ) : audit.data.passed ? (
                <p className="flex items-center gap-2">
                  <CheckCircle2 className="size-4 text-status-good" aria-hidden />
                  All {audit.data.checks.length} checks pass
                </p>
              ) : (
                <ul className="space-y-1">
                  {failedChecks.map((c) => (
                    <li key={c.name} className="flex items-center gap-2">
                      <XCircle className="size-4 text-status-critical" aria-hidden />
                      <span className="sr-only">Failed:</span> {c.name}
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Recipe</CardTitle>
            </CardHeader>
            <CardContent className="space-y-1 text-sm">
              <Row k="Seed" v={String(m.config.seed)} />
              <Row
                k="Allocation"
                v={`${m.config.allocation} · oversample ×${m.config.oversample}`}
              />
              <Row k="Generator" v={m.generator_version} />
              <Row k="Config hash" v={m.config_hash} mono />
              <Row k="Built" v={formatDateTime(m.created_at)} />
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  )
}

function Row({ k, v, mono }: { k: string; v: string; mono?: boolean }) {
  return (
    <div className="flex justify-between gap-4">
      <span className="text-muted-foreground">{k}</span>
      <span className={mono ? "font-mono text-xs" : "tabular-nums"}>{v}</span>
    </div>
  )
}
