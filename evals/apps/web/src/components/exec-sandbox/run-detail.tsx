"use client"

import { useMemo, useState } from "react"

import { FilterSelect } from "@/components/app/filter-select"
import { QueryError, TableSkeleton } from "@/components/app/query-state"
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
import type { EsBreakdown, EsGradeRow, EsRunOut } from "@/lib/api/client"
import { useExecRun } from "@/lib/api/exec-sandbox"
import { formatDateTime, formatPercent } from "@/lib/format"

import { GradeSheet } from "./grade-sheet"
import { AgreementMark, KindBadge, RateTile, StatTile, VerdictBadge, VERDICTS } from "./primitives"
import { VerdictBars } from "./verdict-bars"

export function RunDetail({ runId }: { runId: string }) {
  const run = useExecRun(runId)
  if (run.isPending) return <TableSkeleton rows={8} />
  if (run.error) return <QueryError error={run.error} title="Could not load the run" />
  return <RunBody run={run.data} />
}

export function RunBody({ run }: { run: EsRunOut }) {
  const m = run.metrics
  const tb = m.text_baseline
  const labelled = m.label_agreement != null
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-base">{run.id}</span>
            <Badge variant="outline">{run.config.source}</Badge>
            <Badge variant="outline">backend: {run.backend}</Badge>
          </CardTitle>
          <CardDescription>
            {formatDateTime(run.created_at)} · seed {run.seed} · {run.duration_s.toFixed(1)} s ·{" "}
            {m.graded} graded
            {m.harness_errors > 0 && (
              <span className="text-status-critical">
                {" "}
                · {m.harness_errors} harness errors (excluded from every rate)
              </span>
            )}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <RateTile
              label="Execution accuracy"
              neutral
              estimate={m.execution_accuracy}
              help="Share of candidates whose every answer matched the reference on every hidden variant and case, with no sandbox violation. 95% Wilson interval."
            />
            <RateTile
              label="Visible-only accuracy"
              neutral
              estimate={m.visible_only_accuracy}
              help="What accuracy would be if only the visible warehouse or the prompt's examples were checked. The gap to execution accuracy is answers that only fit what they could see."
            />
            <RateTile
              label="Result-set match (SQL)"
              neutral
              estimate={m.result_set_match}
              help="Share of (query, warehouse variant) pairs whose result set equals the reference's: multisets of rows, order only where the task asks for it."
            />
            <RateTile
              label="Test pass rate (Python)"
              neutral
              estimate={m.test_pass_rate}
              help="Share of individual Python cases (examples, hidden and differential) answered like the reference."
            />
          </div>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <StatTile
              label="Sandbox violation attempts"
              value={String(m.violation_attempts)}
              help="Candidates the guard caught trying to reach the network, host files, processes or native code."
            />
            <StatTile
              label="Overfit gap"
              value={m.overfit_gap == null ? "n/a" : `${(m.overfit_gap * 100).toFixed(1)} pts`}
              help="Visible-only accuracy minus execution accuracy."
            />
            {labelled ? (
              <RateTile
                label="Grader agrees with labels"
                threshold={1}
                estimate={m.label_agreement}
                help="Pool and profile runs: share of verdicts equal to the verdict the candidate was written to get. Anything below 100% is a grader bug."
              />
            ) : (
              <StatTile
                label="Grader agrees with labels"
                value="unlabelled"
                help="Live answers carry no label."
              />
            )}
            <RateTile
              label="Reading the code agrees"
              neutral
              estimate={tb.agreement}
              help={`The baseline: call it a pass when the code is at least ${formatPercent(tb.threshold)} similar to the reference. It passed ${tb.false_pass} wrong candidates and failed ${tb.false_fail} correct ones.`}
            />
          </div>
        </CardContent>
      </Card>
      <div className="grid gap-4 lg:grid-cols-2">
        <VerdictBars counts={m.verdicts} />
        <TextBaselineCard run={run} />
      </div>
      <BreakdownCard title="By task" rows={m.by_task} />
      <GradesCard run={run} />
    </div>
  )
}

function TextBaselineCard({ run }: { run: EsRunOut }) {
  const tb = run.metrics.text_baseline
  const grades = run.grades.filter((g) => g.verdict !== "error")
  const cells = {
    tp: grades.filter((g) => g.text_verdict === "pass" && g.verdict === "pass").length,
    fp: tb.false_pass,
    fn: tb.false_fail,
    tn: grades.filter((g) => g.text_verdict === "fail" && g.verdict !== "pass").length,
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">Execution vs reading the code</CardTitle>
        <CardDescription className="text-xs">
          A grader that compares code text with the reference (≥ {formatPercent(tb.threshold)}{" "}
          similar = pass), against the execution verdict.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <Table aria-label="Text baseline against execution">
          <TableHeader>
            <TableRow>
              <TableHead />
              <TableHead className="text-right">Execution: pass</TableHead>
              <TableHead className="text-right">Execution: not pass</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            <TableRow>
              <TableHead>Text says pass</TableHead>
              <TableCell className="text-right tabular-nums">{cells.tp}</TableCell>
              <TableCell className="text-right font-medium text-status-critical tabular-nums">
                {cells.fp} wrong passed
              </TableCell>
            </TableRow>
            <TableRow>
              <TableHead>Text says fail</TableHead>
              <TableCell className="text-right font-medium text-status-critical tabular-nums">
                {cells.fn} correct failed
              </TableCell>
              <TableCell className="text-right tabular-nums">{cells.tn}</TableCell>
            </TableRow>
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  )
}

function BreakdownCard({ title, rows }: { title: string; rows: readonly EsBreakdown[] }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">{title}</CardTitle>
      </CardHeader>
      <CardContent className="max-h-96 overflow-y-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Task</TableHead>
              <TableHead className="text-right">Graded</TableHead>
              <TableHead className="text-right">Pass</TableHead>
              <TableHead className="text-right">Accuracy [95% CI]</TableHead>
              <TableHead>Other verdicts</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((r) => (
              <TableRow key={r.key}>
                <TableCell className="font-mono text-xs">{r.key}</TableCell>
                <TableCell className="text-right tabular-nums">{r.n}</TableCell>
                <TableCell className="text-right tabular-nums">{r.passed}</TableCell>
                <TableCell className="text-right text-xs tabular-nums">
                  {r.accuracy
                    ? `${formatPercent(r.accuracy.value)} [${formatPercent(r.accuracy.lower)}, ${formatPercent(r.accuracy.upper)}]`
                    : "n/a"}
                </TableCell>
                <TableCell className="text-xs whitespace-normal text-muted-foreground">
                  {Object.entries(r.verdicts)
                    .filter(([v]) => v !== "pass")
                    .map(([v, n]) => `${VERDICTS[v as keyof typeof VERDICTS]?.label ?? v} ${n}`)
                    .join(" · ")}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  )
}

function GradesCard({ run }: { run: EsRunOut }) {
  const [verdict, setVerdict] = useState<string>()
  const [kind, setKind] = useState<string>()
  const [agreement, setAgreement] = useState<string>()
  const [picked, setPicked] = useState<EsGradeRow>()
  const rows = useMemo(
    () =>
      run.grades.filter(
        (g) =>
          (!verdict || g.verdict === verdict) &&
          (!kind || g.kind === kind) &&
          (!agreement ||
            (agreement === "disagrees"
              ? g.expected != null && g.expected !== g.verdict
              : agreement === "text wrong"
                ? (g.text_verdict === "pass") !== (g.verdict === "pass")
                : g.expected === g.verdict)),
      ),
    [run.grades, verdict, kind, agreement],
  )
  const verdicts = [...new Set(run.grades.map((g) => g.verdict))]
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">Every verdict</CardTitle>
        <CardDescription className="text-xs">
          Select a row for the code, each case and why it got its verdict.
        </CardDescription>
        <div className="flex flex-wrap gap-2 pt-2">
          <FilterSelect label="Verdicts" value={verdict} options={verdicts} onChange={setVerdict} />
          <FilterSelect label="Kinds" value={kind} options={["sql", "python"]} onChange={setKind} />
          <FilterSelect
            label="Labels"
            value={agreement}
            options={["as labelled", "disagrees", "text wrong"]}
            onChange={setAgreement}
            className="w-44"
          />
          <span className="self-center text-xs text-muted-foreground">
            {rows.length} of {run.grades.length}
          </span>
        </div>
      </CardHeader>
      <CardContent className="max-h-[32rem] overflow-y-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Task</TableHead>
              <TableHead>Candidate</TableHead>
              <TableHead>Verdict</TableHead>
              <TableHead>Label</TableHead>
              <TableHead className="text-right">Cases</TableHead>
              <TableHead className="text-right">Text sim.</TableHead>
              <TableHead>Why</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((g) => (
              <TableRow
                key={g.candidate_id}
                className="cursor-pointer"
                onClick={() => setPicked(g)}
              >
                <TableCell className="text-xs">
                  <div className="flex items-center gap-1.5">
                    <KindBadge kind={g.kind} />
                    <span className="font-mono">{g.task_id.replace(/^(sql|py)_/, "")}</span>
                  </div>
                </TableCell>
                <TableCell className="font-mono text-xs">{g.label}</TableCell>
                <TableCell>
                  <VerdictBadge verdict={g.verdict as keyof typeof VERDICTS} />
                </TableCell>
                <TableCell>
                  <AgreementMark expected={g.expected} verdict={g.verdict} />
                </TableCell>
                <TableCell className="text-right text-xs tabular-nums">
                  {g.cases_total ? `${g.cases_passed}/${g.cases_total}` : "–"}
                </TableCell>
                <TableCell className="text-right text-xs tabular-nums">
                  {formatPercent(g.text_similarity)}
                </TableCell>
                <TableCell className="max-w-80 truncate text-xs text-muted-foreground">
                  {g.detail}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent>
      <GradeSheet
        runId={run.id}
        row={picked}
        onOpenChange={(open) => !open && setPicked(undefined)}
      />
    </Card>
  )
}
