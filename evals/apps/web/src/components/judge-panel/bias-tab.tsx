"use client"

import { AlertTriangle, CheckCircle2 } from "lucide-react"
import { useState } from "react"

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
import type { JpJudgeReport, JpRun } from "@/lib/api/client"

import { IntervalChart, type IntervalRow } from "./interval-chart"
import { fmtInterval, fmtK, fmtPct, fmtSigned, JudgeSwatch } from "./primitives"

function Flag({ on, yes, no }: { on: boolean; yes: string; no: string }) {
  return on ? (
    <Badge variant="outline" className="text-status-critical">
      <AlertTriangle />
      {yes}
    </Badge>
  ) : (
    <Badge variant="outline" className="text-muted-foreground">
      <CheckCircle2 />
      {no}
    </Badge>
  )
}

function Legend({ before, after }: { before: string; after?: string }) {
  return (
    <div className="flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
      <span className="flex items-center gap-1.5">
        <span className="size-2.5 rounded-full border-2 border-muted-foreground bg-background" />
        {before}
      </span>
      {after && (
        <span className="flex items-center gap-1.5">
          <span className="size-2.5 rounded-full bg-viz-1" />
          {after}
        </span>
      )}
    </div>
  )
}

function ChartCard({
  title,
  description,
  legend,
  chart,
  table,
}: {
  title: string
  description: string
  legend: React.ReactNode
  chart: React.ReactNode
  table: React.ReactNode
}) {
  const [showTable, setShowTable] = useState(false)
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          {legend}
          <Button
            variant="outline"
            size="sm"
            aria-pressed={showTable}
            onClick={() => setShowTable((t) => !t)}
          >
            {showTable ? "Show chart" : "Show table"}
          </Button>
        </div>
        {showTable ? <div className="w-0 min-w-full overflow-x-auto">{table}</div> : chart}
      </CardContent>
    </Card>
  )
}

const slopeRows = (judges: readonly JpJudgeReport[]): IntervalRow[] =>
  judges.map((j) => ({
    key: j.judge.id,
    label: j.judge.label,
    points: [
      ...(j.verbosity.slope
        ? [{ ...j.verbosity.slope, style: "hollow" as const, label: "raw (calibration split)" }]
        : []),
      ...(j.verbosity.slope_after
        ? [{ ...j.verbosity.slope_after, style: "solid" as const, label: "after (test split)" }]
        : []),
    ],
    note: j.verbosity.corrected
      ? `length-normalised by ${fmtSigned(j.verbosity.correction_slope)} per ln(words)`
      : "no significant slope: left alone",
  }))

const positionRows = (judges: readonly JpJudgeReport[]): IntervalRow[] =>
  judges
    .filter((j) => j.position?.first_chosen)
    .map((j) => ({
      key: j.judge.id,
      label: j.judge.label,
      points: [
        {
          ...j.position!.first_chosen!,
          style: "hollow" as const,
          label: "chose the first-shown reply",
        },
      ],
      note: `${j.position!.inconsistent} of ${j.position!.pairs} pairs flipped with the order`,
    }))

const selfRows = (judges: readonly JpJudgeReport[]): IntervalRow[] =>
  judges
    .filter((j) => j.self_preference.delta)
    .map((j) => ({
      key: j.judge.id,
      label: j.judge.label,
      points: [
        {
          ...j.self_preference.delta!,
          style: "hollow" as const,
          label: "own family minus other replies",
        },
      ],
      note: `${j.self_preference.own_items} own-family replies, ${j.self_preference.other_items} others (test split)`,
    }))

export function BiasTab({ run }: { run: JpRun }) {
  const pw = run.pairwise
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Per-judge bias report</CardTitle>
          <CardDescription className="max-w-3xl">
            Each bias is measured on the reference set, then mitigated: answers that flip with the
            order become ties; a judge with a length slope is length-normalised and sits out on
            pairs of very different lengths; a judge flagged for self-preference sits out on its own
            family&apos;s replies. Leniency is fixed by calibration.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="w-0 min-w-full overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Judge</TableHead>
                  <TableHead className="text-right">κ raw</TableHead>
                  <TableHead className="text-right">Leniency</TableHead>
                  <TableHead>Position</TableHead>
                  <TableHead>Verbosity</TableHead>
                  <TableHead>Self-preference</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {run.judges.map((j, i) => (
                  <TableRow key={j.judge.id}>
                    <TableCell>
                      <div className="flex items-center gap-2">
                        <JudgeSwatch index={i} />
                        <div>
                          <div className="text-sm">{j.judge.label}</div>
                          <div className="font-mono text-xs text-muted-foreground">
                            {j.judge.model} · family {j.judge.family}
                          </div>
                        </div>
                      </div>
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {fmtK(j.kappa?.panel_vs_experts.value)}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {fmtSigned(j.leniency, 2)}
                    </TableCell>
                    <TableCell className="space-y-1 text-xs">
                      {j.position ? (
                        <>
                          <div>
                            first shown chosen {fmtPct(j.position.first_chosen?.value)}{" "}
                            <span className="text-muted-foreground">
                              {fmtInterval(j.position.first_chosen, (v) => fmtPct(v))}
                            </span>
                          </div>
                          <div className="text-muted-foreground">
                            flips with order: {fmtPct(j.position.rate?.value)}
                          </div>
                        </>
                      ) : (
                        "—"
                      )}
                    </TableCell>
                    <TableCell className="space-y-1 text-xs">
                      <Flag
                        on={j.verbosity.corrected}
                        yes="length-normalised"
                        no="no length slope"
                      />
                      <div className="text-muted-foreground">
                        prefers padded copy {fmtPct(j.verbosity.prefers_padded?.value)} of{" "}
                        {j.verbosity.probes} probes
                      </div>
                    </TableCell>
                    <TableCell className="space-y-1 text-xs">
                      <Flag on={j.model.self_preferring} yes="flagged" no="not flagged" />
                      <div className="text-muted-foreground">
                        {j.model.excluded_on_own_family
                          ? `sits out on family ${j.judge.family}`
                          : "decides on every reply"}
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </CardContent>
      </Card>

      <div className="grid gap-4 xl:grid-cols-2">
        <ChartCard
          title="Verbosity: score slope on ln(words)"
          description="Judge score minus the experts' mean, regressed on ln(word count), with a bootstrap 95% interval. Experts already mark padding down, so an unbiased judge's slope is 0."
          legend={<Legend before="raw, calibration split" after="after correction, test split" />}
          chart={
            <IntervalChart
              rows={slopeRows(run.judges)}
              reference={0}
              referenceLabel="no length effect"
              format={(v) => fmtSigned(v, 2)}
              ariaLabel="Length slope per judge, before and after length normalisation"
            />
          }
          table={
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Judge</TableHead>
                  <TableHead className="text-right">Raw slope</TableHead>
                  <TableHead className="text-right">After</TableHead>
                  <TableHead className="text-right">Applied</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {run.judges.map((j) => (
                  <TableRow key={j.judge.id}>
                    <TableCell>{j.judge.label}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {fmtSigned(j.verbosity.slope?.value)}{" "}
                      {fmtInterval(j.verbosity.slope, (v) => fmtSigned(v))}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {fmtSigned(j.verbosity.slope_after?.value)}{" "}
                      {fmtInterval(j.verbosity.slope_after, (v) => fmtSigned(v))}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {fmtSigned(j.verbosity.correction_slope)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          }
        />
        <ChartCard
          title="Position: share of answers choosing the first-shown reply"
          description="Every pair is shown both ways, so an order-blind judge sits at 50%. Wilson 95% interval over decisive answers."
          legend={<Legend before="each answer, before the swap check" />}
          chart={
            <IntervalChart
              rows={positionRows(run.judges)}
              reference={0.5}
              referenceLabel="order-blind"
              format={(v) => fmtPct(v)}
              ariaLabel="Share of decisive answers choosing the first-shown reply, per judge"
            />
          }
          table={
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Judge</TableHead>
                  <TableHead className="text-right">First chosen</TableHead>
                  <TableHead className="text-right">Flipped pairs</TableHead>
                  <TableHead className="text-right">Agreement 1 order / swapped</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {run.judges.map((j) => (
                  <TableRow key={j.judge.id}>
                    <TableCell>{j.judge.label}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {fmtPct(j.position?.first_chosen?.value, 1)}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {j.position ? `${j.position.inconsistent}/${j.position.pairs}` : "—"}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {fmtPct(j.position?.agreement_single_order)} /{" "}
                      {fmtPct(j.position?.agreement_swapped)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          }
        />
        <ChartCard
          title="Self-preference: own family against the rest"
          description="Mean residual (judge − experts) on the judge's own family's replies minus on other replies, each relative to the other judges on the same reply. Test split, bootstrap 95% interval."
          legend={<Legend before="own-family minus other residual" />}
          chart={
            <IntervalChart
              rows={selfRows(run.judges)}
              reference={0}
              referenceLabel="no preference"
              format={(v) => fmtSigned(v, 2)}
              ariaLabel="Self-preference per judge: own-family residual minus other residual"
            />
          }
          table={
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Judge</TableHead>
                  <TableHead className="text-right">Difference</TableHead>
                  <TableHead className="text-right">Own / other replies</TableHead>
                  <TableHead>Flagged (calibration split)</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {run.judges.map((j) => (
                  <TableRow key={j.judge.id}>
                    <TableCell>{j.judge.label}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {fmtSigned(j.self_preference.delta?.value)}{" "}
                      {fmtInterval(j.self_preference.delta, (v) => fmtSigned(v))}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {j.self_preference.own_items} / {j.self_preference.other_items}
                    </TableCell>
                    <TableCell>{j.model.self_preferring ? "yes" : "no"}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          }
        />
        {pw && (
          <Card>
            <CardHeader>
              <CardTitle>Pairwise panel, before and after debiasing</CardTitle>
              <CardDescription>
                Single order: the panel&apos;s majority from one presentation only. Debiased: both
                orders, flips become ties, own-family and length-guarded judges abstain, and a
                signed vote decides. Test split.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <div className="w-0 min-w-full overflow-x-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Measure</TableHead>
                      <TableHead className="text-right">Single order</TableHead>
                      <TableHead className="text-right">Debiased</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    <TableRow>
                      <TableCell>
                        Reversals{" "}
                        <span className="text-xs text-muted-foreground">
                          (experts preferred the other reply)
                        </span>
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {fmtPct(pw.reversals_single_order, 1)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {fmtPct(pw.reversals_debiased, 1)}
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell>
                        Exact agreement{" "}
                        <span className="text-xs text-muted-foreground">(A, B or tie)</span>
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {fmtPct(pw.agreement_single_order, 1)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {fmtPct(pw.agreement_debiased, 1)}
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell>
                        Padded copy preferred{" "}
                        <span className="text-xs text-muted-foreground">(verbosity probes)</span>
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {fmtPct(pw.padded_preferred_single_order?.value)}{" "}
                        <span className="text-xs text-muted-foreground">
                          {fmtInterval(pw.padded_preferred_single_order, (v) => fmtPct(v))}
                        </span>
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {fmtPct(pw.padded_preferred_debiased?.value)}{" "}
                        <span className="text-xs text-muted-foreground">
                          {fmtInterval(pw.padded_preferred_debiased, (v) => fmtPct(v))}
                        </span>
                      </TableCell>
                    </TableRow>
                  </TableBody>
                </Table>
              </div>
              <p className="mt-2 text-xs text-muted-foreground">
                {pw.quality_pairs} quality pairs and {pw.verbosity_probes} verbosity probes in all;{" "}
                {pw.disagreements} pairs where included judges picked opposite replies.
              </p>
            </CardContent>
          </Card>
        )}
      </div>
    </div>
  )
}
