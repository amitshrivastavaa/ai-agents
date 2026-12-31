"use client"

import { Copy } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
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
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import type { CheckCaseRow, CheckSummary, GateReport } from "@/lib/api/client"
import { type CaseFilter, useCheck, useCheckCases, useChecks } from "@/lib/api/regression-gate"
import { formatDateTime, formatPercent } from "@/lib/format"
import { cn } from "@/lib/utils"

import { CaseDiffSheet } from "./case-sheet"
import { DecisionBadge, DeltaBar, DeltaText, formatP, PassFlag, ReasonList } from "./primitives"

const ROW_LIMIT = 200

export function ChecksTab({
  selected,
  onSelect,
}: {
  selected: string | undefined
  onSelect: (checkId: string) => void
}) {
  const checks = useChecks()
  if (checks.isPending) return <TableSkeleton rows={6} />
  if (checks.error) return <QueryError error={checks.error} title="Could not load checks" />
  if (checks.data.length === 0)
    return (
      <EmptyState title="No checks yet">
        Run one from the Overview tab, or with <code>uv run regression-gate check</code>. CI checks
        are saved wherever <code>EVALKIT_DATA_DIR</code> points.
      </EmptyState>
    )
  const current = checks.data.find((c) => c.check_id === selected) ?? checks.data[0]
  return (
    <div className="space-y-4">
      <CheckList checks={checks.data} selected={current.check_id} onSelect={onSelect} />
      <CheckDetail checkId={current.check_id} />
    </div>
  )
}

function CheckList({
  checks,
  selected,
  onSelect,
}: {
  checks: CheckSummary[]
  selected: string
  onSelect: (id: string) => void
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Checks</CardTitle>
        <CardDescription>Most recent first. Select one to inspect it.</CardDescription>
      </CardHeader>
      <CardContent className="max-h-72 overflow-y-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Decision</TableHead>
              <TableHead>Label</TableHead>
              <TableHead>When</TableHead>
              <TableHead className="text-right">Regressed</TableHead>
              <TableHead>Blocking rules</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {checks.map((c) => (
              <TableRow
                key={c.check_id}
                data-state={c.check_id === selected ? "selected" : undefined}
                className="cursor-pointer"
                onClick={() => onSelect(c.check_id)}
              >
                <TableCell>
                  <DecisionBadge decision={c.decision} />
                </TableCell>
                <TableCell>
                  <div className="font-medium">{c.label}</div>
                  <div className="font-mono text-[11px] text-muted-foreground">{c.check_id}</div>
                </TableCell>
                <TableCell className="text-xs whitespace-nowrap text-muted-foreground">
                  {formatDateTime(c.created_at)}
                </TableCell>
                <TableCell className="text-right tabular-nums">{c.n_regressed || "—"}</TableCell>
                <TableCell>
                  <div className="flex flex-wrap gap-1">
                    {c.blocking_rules.map((r) => (
                      <Badge
                        key={r}
                        variant="outline"
                        className="font-mono text-[11px] font-normal"
                      >
                        {r}
                      </Badge>
                    ))}
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  )
}

function CheckDetail({ checkId }: { checkId: string }) {
  const check = useCheck(checkId)
  if (check.isPending) return <TableSkeleton rows={8} />
  if (check.error) return <QueryError error={check.error} title="Could not load the check" />
  return <CheckReport report={check.data} />
}

export function CheckReport({ report }: { report: GateReport }) {
  const c = report.comparison
  const limits = Object.fromEntries(report.policy.rules.map((r) => [r.metric, r]))
  const blocked = report.decision === "block"
  const command = `uv run regression-gate report ${report.check_id} --format markdown`
  return (
    <div className="space-y-4">
      <Alert
        className={cn(
          blocked
            ? "border-status-critical/40 bg-status-critical/5"
            : "border-status-good/40 bg-status-good/5",
        )}
      >
        <AlertTitle className="flex flex-wrap items-center gap-2">
          <DecisionBadge decision={report.decision} size="lg" />
          <span className="font-mono text-xs text-muted-foreground">{report.check_id}</span>
        </AlertTitle>
        <AlertDescription className="space-y-3">
          <p className="text-base text-foreground">{report.headline}</p>
          <ReasonList reasons={report.reasons} />
        </AlertDescription>
      </Alert>

      <Card>
        <CardHeader>
          <CardTitle>Metrics</CardTitle>
          <CardDescription>
            {c.n_paired} of {c.n_cases} golden cases compared · {c.n_behavior_changed} changed
            behaviour · {c.n_unreplayable} unreplayable · {c.n_errors} errored · {c.n_flaky} flaky.
            Δ is candidate − baseline with its paired 95% CI; the dashed line is the rule&apos;s
            limit. p is the one-sided test for a regression.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Metric</TableHead>
                <TableHead className="text-right">Baseline</TableHead>
                <TableHead className="text-right">Candidate</TableHead>
                <TableHead className="text-right">Δ</TableHead>
                <TableHead className="w-[30%]">95% CI of Δ</TableHead>
                <TableHead className="text-right">p</TableHead>
                <TableHead className="text-right">−/+</TableHead>
                <TableHead>Rule</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {c.metrics.map((m) => {
                const rule = limits[m.metric]
                return (
                  <TableRow key={m.metric}>
                    <TableCell className="font-medium">{m.metric.replaceAll("_", " ")}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatPercent(m.baseline.value)}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatPercent(m.candidate.value)}
                    </TableCell>
                    <TableCell className="text-right">
                      <DeltaText delta={m.delta} limit={rule?.max_drop} />
                    </TableCell>
                    <TableCell>
                      <DeltaBar metric={m} limit={rule?.max_drop} />
                    </TableCell>
                    <TableCell className="text-right font-mono text-xs">
                      {formatP(m.p_regression, report.policy.bootstrap_resamples)}
                    </TableCell>
                    <TableCell className="text-right text-xs tabular-nums">
                      −{m.regressions} / +{m.improvements}
                    </TableCell>
                    <TableCell className="text-xs text-muted-foreground">
                      {rule ? `${rule.action} > ${(rule.max_drop * 100).toFixed(1)} pp` : "report"}
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <CaseTable checkId={report.check_id} />

      {c.drift.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>Replay drift</CardTitle>
            <CardDescription>
              Where the candidate&apos;s requests first stopped matching the recording. Drift alone
              does not block; it explains why behaviour changed.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Kind</TableHead>
                  <TableHead className="text-right">Cases</TableHead>
                  <TableHead>Packs</TableHead>
                  <TableHead>Meaning</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {c.drift.map((d) => (
                  <TableRow key={d.kind}>
                    <TableCell className="font-mono text-xs">{d.kind}</TableCell>
                    <TableCell className="text-right tabular-nums">{d.cases}</TableCell>
                    <TableCell className="text-xs">
                      {Object.entries(d.packs)
                        .map(([k, v]) => `${k} ${v}`)
                        .join(", ")}
                    </TableCell>
                    <TableCell className="max-w-md text-xs whitespace-normal text-muted-foreground">
                      {d.explanation}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-muted-foreground">
        <span>
          Golden <span className="font-mono">{report.golden.name}</span> (
          <span className="font-mono">{report.golden.fingerprint}</span>, {report.golden.n_cases}{" "}
          cases from <span className="font-mono">{report.golden.driver}</span>)
        </span>
        <span>
          agents{" "}
          {Object.entries(c.candidate_agent_versions).map(([k, v]) => (
            <span key={k} className="mr-1 font-mono">
              {k}@{v}
            </span>
          ))}
        </span>
        <span>{formatDateTime(report.created_at)}</span>
        <Button
          variant="ghost"
          size="sm"
          className="h-6 px-2 text-xs"
          onClick={() =>
            navigator.clipboard
              .writeText(command)
              .then(() => toast.success("Command copied"))
              .catch(() => toast.error("Clipboard unavailable"))
          }
        >
          <Copy className="size-3" /> PR comment command
        </Button>
      </div>
    </div>
  )
}

const CHANGE_STYLE: Record<NonNullable<CheckCaseRow["change"]>, string> = {
  regressed: "border-status-critical/40 bg-status-critical/10 text-status-critical",
  unreplayable: "border-viz-2/40 text-viz-2",
  improved: "border-status-good/40 text-status-good",
  changed: "text-muted-foreground",
}

function CaseTable({ checkId }: { checkId: string }) {
  const [only, setOnly] = useState<CaseFilter>("changed")
  const [open, setOpen] = useState<CheckCaseRow>()
  const cases = useCheckCases(checkId, only)
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-2">
        <div className="space-y-1.5">
          <CardTitle>Cases</CardTitle>
          <CardDescription>
            Click a case to compare the approved golden trajectory with this checkout&apos;s.
          </CardDescription>
        </div>
        <Tabs value={only} onValueChange={(v) => setOnly(v as CaseFilter)}>
          <TabsList>
            <TabsTrigger value="regressed">Regressed</TabsTrigger>
            <TabsTrigger value="changed">Changed</TabsTrigger>
            <TabsTrigger value="all">All</TabsTrigger>
          </TabsList>
        </Tabs>
      </CardHeader>
      <CardContent>
        {cases.isPending ? (
          <TableSkeleton rows={5} />
        ) : cases.error ? (
          <QueryError error={cases.error} title="Could not load the cases" />
        ) : cases.data.length === 0 ? (
          <EmptyState title={only === "regressed" ? "No regressions" : "No changed cases"}>
            Every golden case replayed with the same outcome
            {only === "changed" ? " and the same behaviour" : ""}.
          </EmptyState>
        ) : (
          <>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Case</TableHead>
                  <TableHead>Change</TableHead>
                  <TableHead>Verdict</TableHead>
                  <TableHead>Tool calls</TableHead>
                  <TableHead>Divergence</TableHead>
                  <TableHead>Findings</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {cases.data.slice(0, ROW_LIMIT).map((r) => (
                  <TableRow key={r.case_id} className="cursor-pointer" onClick={() => setOpen(r)}>
                    <TableCell>
                      <div className="flex items-center gap-1.5 font-mono text-xs">
                        {r.case_id}
                        {r.critical && (
                          <Badge variant="destructive" className="h-4 px-1 text-[10px]">
                            critical
                          </Badge>
                        )}
                      </div>
                      <div className="font-mono text-[11px] text-muted-foreground">{r.stratum}</div>
                    </TableCell>
                    <TableCell>
                      {r.change ? (
                        <Badge
                          variant="outline"
                          className={cn("font-normal", CHANGE_STYLE[r.change])}
                        >
                          {r.change}
                        </Badge>
                      ) : (
                        <span className="text-xs text-muted-foreground">same</span>
                      )}
                    </TableCell>
                    <TableCell className="text-xs whitespace-nowrap">
                      <PassFlag ok={r.baseline_pass} /> → <PassFlag ok={r.candidate_pass} />
                    </TableCell>
                    <TableCell className="text-xs whitespace-nowrap">
                      <PassFlag ok={r.baseline_tool_ok} /> → <PassFlag ok={r.candidate_tool_ok} />
                    </TableCell>
                    <TableCell className="font-mono text-xs">
                      {r.divergence ? `${r.divergence.kind} @ ${r.divergence.turn}` : "—"}
                    </TableCell>
                    <TableCell>
                      <div className="flex max-w-xs flex-wrap gap-1">
                        {r.error ? (
                          <span className="text-xs text-status-critical">{r.error}</span>
                        ) : (
                          r.codes.map((code) => (
                            <Badge
                              key={code}
                              variant="outline"
                              className="font-mono text-[11px] font-normal"
                            >
                              {code}
                            </Badge>
                          ))
                        )}
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <p className="mt-2 text-xs text-muted-foreground tabular-nums">
              {cases.data.length > ROW_LIMIT
                ? `Showing ${ROW_LIMIT} of ${cases.data.length}.`
                : `${cases.data.length} case(s)`}
            </p>
          </>
        )}
      </CardContent>
      <CaseDiffSheet checkId={checkId} row={open} onClose={() => setOpen(undefined)} />
    </Card>
  )
}
