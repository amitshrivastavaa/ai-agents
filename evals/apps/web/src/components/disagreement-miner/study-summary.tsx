"use client"

import { AlertTriangle } from "lucide-react"

import { StatTile } from "@/components/chaos-harness/primitives"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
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
import type { DmOverview, DmStudyOut } from "@/lib/api/client"
import { formatPercent } from "@/lib/format"
import { cn } from "@/lib/utils"

import { KappaChart } from "./kappa-chart"
import { fmtK, fmtSigned } from "./primitives"
import { RoundsPanel } from "./rounds-panel"

export function StudySummary({ study, overview }: { study: DmStudyOut; overview: DmOverview }) {
  const final = study.rubrics[study.rubrics.length - 1]
  const adopted = study.rounds.reduce((n, r) => n + r.adopted.length, 0)
  const proposals = study.rounds.reduce((n, r) => n + r.proposals.length, 0)
  const before = study.disagreements_v1.judge_lenient + study.disagreements_v1.judge_strict
  const after = study.disagreements_final.judge_lenient + study.disagreements_final.judge_strict
  const testN = study.final.reduce((n, f) => n + f.n, 0)
  const testDisV1 = study.final.reduce((n, f) => n + f.disagreement_v1.value * f.n, 0)
  const testDisF = study.final.reduce((n, f) => n + f.disagreement_final.value * f.n, 0)
  return (
    <div className="space-y-4">
      {study.warnings.map((w) => (
        <Alert key={w}>
          <AlertTriangle />
          <AlertTitle>Note</AlertTitle>
          <AlertDescription>{w}</AlertDescription>
        </Alert>
      ))}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatTile
          label="Mean κ on test, v1 → final"
          value={`${fmtK(study.kappa_v1)} → ${fmtK(study.kappa_final)}`}
          help="Quadratic-weighted κ between the judge and the experts' consensus, averaged over criteria, on test items no rule was fitted or gated on."
        />
        <StatTile
          label="Test disagreement, v1 → final"
          value={
            testN ? `${formatPercent(testDisV1 / testN)} → ${formatPercent(testDisF / testN)}` : "–"
          }
          help="Share of test cells (item × criterion with an expert consensus) where the judge's score differs from it."
        />
        <StatTile
          label="Revisions adopted"
          value={`${adopted} of ${proposals}`}
          help={`Proposals drafted from clusters, gated on ${study.splits.validation} validation items. Final rubric: ${final?.version}.`}
        />
        <StatTile
          label="Disagreements, all items"
          value={`${before} → ${after}`}
          help={`Judge-vs-consensus disagreements across all ${
            study.splits.mining + study.splits.validation + study.splits.test
          } items under v1 and under the final rubric (${study.disagreements_v1.humans_split} cells where the experts split are not counted).`}
        />
      </div>
      <Card>
        <CardHeader>
          <CardTitle>Agreement with the experts, held-out test items</CardTitle>
          <CardDescription className="max-w-3xl">
            {study.labelset_name} · judge {study.judge} · drafter {study.drafter} · splits{" "}
            {study.splits.mining}/{study.splits.validation}/{study.splits.test} · seed{" "}
            {study.config.seed} · {study.duration_s.toFixed(1)} s. The experts&apos; ordinal α
            (individual annotators against each other) is shown for reference: κ against the
            majority can exceed it, because the majority averages out each annotator&apos;s noise.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-6">
          {study.final.length ? (
            <KappaChart rows={study.final} />
          ) : (
            <p className="text-sm text-muted-foreground">No test cells with an expert consensus.</p>
          )}
          <FinalTable study={study} />
        </CardContent>
      </Card>
      <RoundsPanel study={study} overview={overview} />
    </div>
  )
}

function FinalTable({ study }: { study: DmStudyOut }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Criterion</TableHead>
          <TableHead className="text-right">n</TableHead>
          <TableHead className="text-right">κ v1</TableHead>
          <TableHead className="text-right">κ final</TableHead>
          <TableHead className="text-right">Lift, 95% CI</TableHead>
          <TableHead className="text-right">p</TableHead>
          <TableHead className="text-right">Disagreement v1 → final</TableHead>
          <TableHead className="text-right">Experts&apos; α</TableHead>
          <TableHead>Rubric</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {study.final.map((f) => {
          const significant = f.lift.lower > 0
          return (
            <TableRow key={f.criterion}>
              <TableCell className="font-medium">{f.criterion}</TableCell>
              <TableCell className="text-right tabular-nums">{f.n}</TableCell>
              <TableCell className="text-right tabular-nums">{fmtK(f.kappa_v1)}</TableCell>
              <TableCell className="text-right tabular-nums">{fmtK(f.kappa_final)}</TableCell>
              <TableCell
                className={cn(
                  "text-right font-mono text-xs tabular-nums",
                  significant && "text-status-good",
                  f.lift.upper < 0 && "text-status-critical",
                )}
              >
                {fmtSigned(f.lift.value)} [{fmtSigned(f.lift.lower)}, {fmtSigned(f.lift.upper)}]
              </TableCell>
              <TableCell className="text-right text-xs tabular-nums">
                {f.changed ? (f.p_value < 0.001 ? "<0.001" : f.p_value.toFixed(3)) : "–"}
              </TableCell>
              <TableCell className="text-right text-xs tabular-nums">
                {formatPercent(f.disagreement_v1.value)} →{" "}
                {formatPercent(f.disagreement_final.value)}
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {f.human_alpha ? fmtK(f.human_alpha.value) : "–"}
              </TableCell>
              <TableCell>
                {f.changed ? (
                  <Badge variant="outline">revised</Badge>
                ) : (
                  <span className="text-xs text-muted-foreground">unchanged</span>
                )}
              </TableCell>
            </TableRow>
          )
        })}
      </TableBody>
    </Table>
  )
}
