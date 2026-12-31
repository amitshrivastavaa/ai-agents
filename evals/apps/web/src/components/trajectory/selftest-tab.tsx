"use client"

import { CheckCircle2, XCircle } from "lucide-react"
import { useState } from "react"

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
import type { PolicyResult } from "@/lib/api/client"
import { type SuiteSplit, useSelfTest } from "@/lib/api/trajectory"
import { formatPercent } from "@/lib/format"

import { EstimateBar, EstimateStat, Stat, VerdictBadge } from "./primitives"

/** Faults with missed or unexpected codes, as compact "code×n" lists. */
function codeList(counts: Record<string, number>): string {
  return Object.entries(counts)
    .sort((a, b) => b[1] - a[1])
    .map(([c, n]) => `${c}×${n}`)
    .join(", ")
}

export function SelfTestTab() {
  const [split, setSplit] = useState<SuiteSplit>()
  const report = useSelfTest(split)

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <FilterSelect
          label="Splits"
          value={split}
          options={["dev", "test"]}
          onChange={(v) => setSplit(v as SuiteSplit | undefined)}
        />
        <p className="text-sm text-muted-foreground">
          Seeded faults are injected into the real agents; the grader must flag exactly the expected
          finding codes, and nothing on the reference agent.
        </p>
      </div>
      {report.isPending ? (
        <TableSkeleton rows={8} />
      ) : report.error ? (
        <QueryError error={report.error} title="Could not run the self-test" />
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Stat
              label="Self-test"
              value={
                report.data.passed ? (
                  <span className="flex items-center gap-2 text-status-good">
                    <CheckCircle2 className="size-6" aria-hidden /> Passed
                  </span>
                ) : (
                  <span className="flex items-center gap-2 text-status-critical">
                    <XCircle className="size-6" aria-hidden /> Failed
                  </span>
                )
              }
              hint={
                <span className="font-mono">
                  {report.data.grader} · {report.data.suite} · {report.data.fingerprint}
                </span>
              }
            />
            <EstimateStat
              label="Detection (exact codes on faulty runs)"
              estimate={report.data.detection}
            />
            <EstimateStat
              label="False positives (reference agent)"
              estimate={report.data.false_positive_rate}
              tone="inverse"
            />
            <Stat
              label="Reference agent"
              value={`${report.data.reference.n_cases - report.data.reference.failures.length}/${report.data.reference.n_cases}`}
              hint="cases graded clean"
            />
          </div>
          <Card>
            <CardHeader>
              <CardTitle>Fault matrix</CardTitle>
              <CardDescription>
                One row per seeded fault. “Exact” requires the finding codes to match the expected
                set precisely (no misses, no extras). Right-answer-wrong-path counts runs whose
                final answer was correct but whose path failed: the case a final-answer-only eval
                cannot see.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Fault</TableHead>
                    <TableHead>Expected</TableHead>
                    <TableHead className="text-right">Cases</TableHead>
                    <TableHead className="w-56">Exact</TableHead>
                    <TableHead className="text-right">Verdict acc.</TableHead>
                    <TableHead className="text-right">Right answer, wrong path</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {[report.data.reference, ...report.data.faults].map((r) => (
                    <FaultRow key={r.policy_id} r={r} />
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </>
      )}
    </div>
  )
}

function FaultRow({ r }: { r: PolicyResult }) {
  const missed = codeList(r.missed_codes)
  const unexpected = codeList(r.unexpected_codes)
  return (
    <TableRow className="align-top">
      <TableCell className="max-w-80">
        <div className="font-mono text-xs font-medium">{r.policy_id}</div>
        <div className="text-xs whitespace-normal text-muted-foreground">{r.description}</div>
        {(missed || unexpected) && (
          <div className="mt-1 space-y-0.5 text-[11px] whitespace-normal">
            {missed && <div className="text-status-critical">missed: {missed}</div>}
            {unexpected && <div className="text-viz-2">unexpected: {unexpected}</div>}
          </div>
        )}
      </TableCell>
      <TableCell className="max-w-64">
        <div className="flex flex-wrap gap-1">
          {r.expected_codes.length === 0 ? (
            <span className="text-xs text-muted-foreground">no findings</span>
          ) : (
            r.expected_codes.map((c) => (
              <Badge key={c} variant="outline" className="font-mono text-[10px] font-normal">
                {c}
              </Badge>
            ))
          )}
          {r.expected_verdict && <VerdictBadge verdict={r.expected_verdict} />}
        </div>
      </TableCell>
      <TableCell className="text-right tabular-nums">{r.n_cases}</TableCell>
      <TableCell>
        <div className="flex items-center gap-2">
          <EstimateBar estimate={r.exact} />
          <span className="w-14 text-right text-xs tabular-nums">
            {formatPercent(r.exact.value)}
          </span>
        </div>
      </TableCell>
      <TableCell className="text-right text-xs tabular-nums">
        {r.verdict_accuracy ? formatPercent(r.verdict_accuracy.value) : "—"}
      </TableCell>
      <TableCell className="text-right text-xs tabular-nums">
        {r.right_answer_wrong_path}/{r.n_cases}
        {r.right_answer_expected && (
          <div className="text-[10px] text-muted-foreground">answer stays right</div>
        )}
      </TableCell>
    </TableRow>
  )
}
