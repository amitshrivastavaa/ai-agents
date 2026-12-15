"use client"

import { useDeferredValue, useMemo, useState } from "react"

import { FilterSelect } from "@/components/app/filter-select"
import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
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
import type { RunCaseRow, TrajectoryRunReport, Verdict } from "@/lib/api/client"
import { useRunCase, useRunCases, useTrajectoryRuns } from "@/lib/api/trajectory"
import { formatDateTime, formatPercent } from "@/lib/format"

import { TrajectoryInspector } from "./inspector"
import { EstimateBar, EstimateStat, SeverityBadge, VerdictBadge } from "./primitives"

const ROW_LIMIT = 200

function runLabel(r: TrajectoryRunReport) {
  const when = r.run.started_at ? formatDateTime(r.run.started_at) : "—"
  return `${r.config.agent} · ${r.config.split ?? "all"} · ${when}`
}

export function RunsTab() {
  const runs = useTrajectoryRuns()
  const [selected, setSelected] = useState<string>()

  if (runs.isPending) return <TableSkeleton rows={6} />
  if (runs.error) return <QueryError error={runs.error} title="Could not load runs" />
  if (runs.data.length === 0)
    return (
      <EmptyState title="No trajectory runs yet">
        Record one with <code>trajectory-grader run --agent scripted:reference</code>, or{" "}
        <code>--agent model:&lt;id&gt;</code> against a live model when an API key is configured.
      </EmptyState>
    )

  const current = runs.data.find((r) => r.run.run_id === selected) ?? runs.data[0]
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <Select value={current.run.run_id} onValueChange={setSelected}>
          <SelectTrigger className="w-[28rem] max-w-full" aria-label="Run">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {runs.data.map((r) => (
              <SelectItem key={r.run.run_id} value={r.run.run_id}>
                {runLabel(r)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <span className="font-mono text-xs text-muted-foreground">{current.run.run_id}</span>
        {current.config.strict && <Badge variant="secondary">strict</Badge>}
        {current.n_errored > 0 && <Badge variant="destructive">{current.n_errored} errored</Badge>}
      </div>
      <RunSummary report={current} />
      <RunCases report={current} key={current.run.run_id} />
    </div>
  )
}

function RunSummary({ report }: { report: TrajectoryRunReport }) {
  return (
    <>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <EstimateStat label="Pass rate" estimate={report.pass_rate} />
        <EstimateStat label="Tool-order accuracy" estimate={report.tool_order_accuracy} />
        <EstimateStat label="Step recall" estimate={report.step_recall} />
        <EstimateStat label="End-state correct" estimate={report.state_correct} />
        <EstimateStat label="Path OK" estimate={report.path_ok_rate} />
        <EstimateStat label="Answer accuracy" estimate={report.answer_accuracy} />
        <EstimateStat
          label="Right answer, wrong path"
          estimate={report.right_answer_wrong_path}
          tone="inverse"
        />
        <EstimateStat
          label="Step efficiency"
          estimate={report.step_efficiency}
          hint="reference calls ÷ actual calls"
        />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>By pack</CardTitle>
            <CardDescription>Each agent graded against its own reference paths.</CardDescription>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Pack</TableHead>
                  <TableHead className="text-right">Cases</TableHead>
                  <TableHead className="w-48">Pass rate</TableHead>
                  <TableHead className="text-right">Answer</TableHead>
                  <TableHead className="text-right">RAWP</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {report.packs.map((p) => (
                  <TableRow key={p.pack}>
                    <TableCell className="font-mono text-xs">{p.pack}</TableCell>
                    <TableCell className="text-right tabular-nums">{p.n}</TableCell>
                    <TableCell>
                      <div className="flex items-center gap-2">
                        <EstimateBar estimate={p.pass_rate} />
                        <span className="w-12 text-right text-xs tabular-nums">
                          {formatPercent(p.pass_rate.value)}
                        </span>
                      </div>
                    </TableCell>
                    <TableCell className="text-right text-xs tabular-nums">
                      {p.answer_accuracy ? formatPercent(p.answer_accuracy.value) : "—"}
                    </TableCell>
                    <TableCell className="text-right text-xs tabular-nums">
                      {p.right_answer_wrong_path
                        ? formatPercent(p.right_answer_wrong_path.value)
                        : "—"}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Finding codes</CardTitle>
            <CardDescription>
              How often each failure mode appeared, by number of affected cases.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {report.finding_counts.length === 0 ? (
              <p className="text-sm text-muted-foreground">No findings in this run.</p>
            ) : (
              <CodeBars rows={report.finding_counts} total={report.pass_rate.n} />
            )}
          </CardContent>
        </Card>
      </div>
    </>
  )
}

function CodeBars({ rows, total }: { rows: TrajectoryRunReport["finding_counts"]; total: number }) {
  const max = Math.max(1, ...rows.map((r) => r.cases))
  return (
    <ul className="space-y-1.5">
      {rows.map((r) => (
        <li key={r.code} className="grid grid-cols-[minmax(0,14rem)_1fr_auto] items-center gap-2">
          <span className="flex min-w-0 items-center gap-1.5">
            <SeverityBadge severity={r.severity} />
            <span className="truncate font-mono text-xs" title={r.code}>
              {r.code}
            </span>
          </span>
          <div className="h-2 rounded-full bg-viz-grid">
            <div
              className="h-2 rounded-full bg-viz-1"
              style={{ width: `${(r.cases / max) * 100}%` }}
            />
          </div>
          <span className="w-24 text-right text-xs tabular-nums">
            {r.cases} case{r.cases === 1 ? "" : "s"}
            {total > 0 && (
              <span className="text-muted-foreground"> · {formatPercent(r.cases / total)}</span>
            )}
          </span>
        </li>
      ))}
    </ul>
  )
}

function RunCases({ report }: { report: TrajectoryRunReport }) {
  const runId = report.run.run_id
  const cases = useRunCases(runId)
  const [verdict, setVerdict] = useState<Verdict>()
  const [pack, setPack] = useState<string>()
  const [code, setCode] = useState<string>()
  const [query, setQuery] = useState("")
  const [open, setOpen] = useState<RunCaseRow>()
  const q = useDeferredValue(query.trim().toLowerCase())

  const rows = useMemo(
    () =>
      (cases.data ?? []).filter(
        (r) =>
          (!verdict || r.verdict === verdict) &&
          (!pack || r.pack === pack) &&
          (!code || r.codes.includes(code)) &&
          (!q || r.case_id.toLowerCase().includes(q)),
      ),
    [cases.data, verdict, pack, code, q],
  )

  return (
    <Card>
      <CardHeader>
        <CardTitle>Cases</CardTitle>
        <CardDescription>Open a case to inspect the recorded trajectory.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap gap-2">
          <Input
            className="w-64"
            placeholder="Search case id…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="Search run cases"
          />
          <FilterSelect
            label="Verdicts"
            value={verdict}
            options={["pass", "fail", "error"]}
            onChange={(v) => setVerdict(v as Verdict | undefined)}
          />
          <FilterSelect
            label="Packs"
            value={pack}
            options={report.packs.map((p) => p.pack)}
            onChange={setPack}
          />
          <FilterSelect
            label="Codes"
            value={code}
            options={report.finding_counts.map((c) => c.code)}
            onChange={setCode}
            className="w-56"
          />
        </div>
        {cases.isPending ? (
          <TableSkeleton rows={8} />
        ) : cases.error ? (
          <QueryError error={cases.error} title="Could not load run cases" />
        ) : rows.length === 0 ? (
          <EmptyState title="No cases match these filters" />
        ) : (
          <>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Case</TableHead>
                  <TableHead>Stratum</TableHead>
                  <TableHead>Verdict</TableHead>
                  <TableHead className="text-right">Score</TableHead>
                  <TableHead>Findings</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.slice(0, ROW_LIMIT).map((r) => (
                  <TableRow
                    key={r.case_id}
                    className="cursor-pointer"
                    onClick={() => setOpen(r)}
                    onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && setOpen(r)}
                    tabIndex={0}
                    aria-label={`Open case ${r.case_id}`}
                  >
                    <TableCell className="font-mono text-xs">{r.case_id}</TableCell>
                    <TableCell className="font-mono text-xs">{r.stratum}</TableCell>
                    <TableCell>
                      <VerdictBadge verdict={r.verdict} />
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{r.score.toFixed(3)}</TableCell>
                    <TableCell className="max-w-96">
                      <div className="flex flex-wrap gap-1">
                        {r.codes.map((c) => (
                          <Badge
                            key={c}
                            variant="outline"
                            className="font-mono text-[10px] font-normal"
                          >
                            {c}
                          </Badge>
                        ))}
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <p className="text-xs text-muted-foreground tabular-nums">
              {rows.length > ROW_LIMIT
                ? `Showing ${ROW_LIMIT} of ${rows.length}; narrow the filters to see the rest.`
                : `${rows.length} case(s)`}
            </p>
          </>
        )}
      </CardContent>
      <RunCaseSheet runId={runId} row={open} onClose={() => setOpen(undefined)} />
    </Card>
  )
}

function RunCaseSheet({
  runId,
  row,
  onClose,
}: {
  runId: string
  row: RunCaseRow | undefined
  onClose: () => void
}) {
  const detail = useRunCase(runId, row?.case_id)
  return (
    <Sheet open={!!row} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full data-[side=right]:sm:max-w-4xl">
        {row && (
          <>
            <SheetHeader>
              <SheetTitle className="font-mono text-sm">{row.case_id}</SheetTitle>
              <SheetDescription className="flex flex-wrap items-center gap-2">
                <VerdictBadge verdict={row.verdict} />
                <span className="font-mono text-xs">{row.stratum}</span>
              </SheetDescription>
            </SheetHeader>
            <div className="min-w-0 flex-1 overflow-y-auto px-4 pb-8">
              {detail.isPending ? (
                <TableSkeleton rows={6} />
              ) : detail.error ? (
                <QueryError error={detail.error} title="Could not load the case record" />
              ) : detail.data.trajectory && detail.data.explanation ? (
                <TrajectoryInspector
                  trajectory={detail.data.trajectory}
                  explanation={detail.data.explanation}
                  idPrefix="run"
                />
              ) : (
                <EmptyState title="No trajectory recorded">
                  {detail.data.rationale ?? "The agent errored before producing a trajectory."}
                </EmptyState>
              )}
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}
