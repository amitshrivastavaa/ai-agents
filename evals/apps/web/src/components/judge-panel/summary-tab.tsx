"use client"

import { CheckCircle2, Download, XCircle } from "lucide-react"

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
import type { JpRun } from "@/lib/api/client"
import { exportUrl } from "@/lib/api/judge-panel"
import { formatDateTime } from "@/lib/format"
import { cn } from "@/lib/utils"

import { AblationChart } from "./ablation-chart"
import {
  fmtInt,
  fmtInterval,
  fmtK,
  fmtPct,
  fmtSigned,
  fmtUsd,
  ModeBadge,
  SimulatedBanner,
  StatTile,
} from "./primitives"

function Check({ ok, children }: { ok: boolean; children: React.ReactNode }) {
  const Icon = ok ? CheckCircle2 : XCircle
  return (
    <li className="flex items-start gap-2 text-sm">
      <Icon
        aria-hidden
        className={cn("mt-0.5 size-4 shrink-0", ok ? "text-status-good" : "text-status-critical")}
      />
      <span>
        <span className="sr-only">{ok ? "Met: " : "Not met: "}</span>
        {children}
      </span>
    </li>
  )
}

export function SummaryTab({ run }: { run: JpRun }) {
  const acc = run.acceptance
  const c = acc.comparison
  const auto = acc.auto_decided
  const q = run.queue
  return (
    <div className="space-y-4">
      {run.mode !== "live" && <SimulatedBanner compact />}
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
          <div className="space-y-1.5">
            <CardTitle className="flex flex-wrap items-center gap-2">
              {run.name} <ModeBadge mode={run.mode} />
              <Badge
                variant={acc.panel_kappa_reaches_experts ? "outline" : "destructive"}
                className={cn(acc.panel_kappa_reaches_experts && "text-status-good")}
              >
                {acc.panel_kappa_reaches_experts ? <CheckCircle2 /> : <XCircle />}
                {acc.panel_kappa_reaches_experts ? "reaches the experts" : "short of the experts"}
              </Badge>
            </CardTitle>
            <CardDescription className="max-w-3xl">
              {fmtInt(run.reference_counts.items ?? 0)} replies (
              {fmtInt(run.reference_counts.test_items ?? 0)} held out for testing),{" "}
              {fmtInt(run.reference_counts.pairs ?? 0)} pairs, each judged in both orders · rubric{" "}
              <span className="font-mono">{run.rubric_version}</span> ·{" "}
              {formatDateTime(run.created_at)} · {run.duration_s.toFixed(1)} s
            </CardDescription>
          </div>
          <Button variant="outline" size="sm" asChild>
            <a href={exportUrl(run.id)} download={`${run.id}.jsonl`}>
              <Download />
              Labels (JSONL)
            </a>
          </Button>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
            <StatTile
              label="Panel κ with an expert"
              value={fmtK(c?.panel_vs_experts.value)}
              help="Quadratic-weighted Cohen's κ between the calibrated panel score and each individual expert's label, pooled over the test split's cells."
            />
            <StatTile
              label="Experts' κ with each other"
              value={fmtK(c?.experts_vs_experts.value)}
              help="The same statistic between every pair of experts on the same cells: the bar the panel has to reach."
            />
            <StatTile
              label="Difference"
              value={fmtSigned(c?.difference.value)}
              help={`Panel minus experts, with a 95% bootstrap interval over replies ${fmtInterval(c?.difference, (v) => fmtSigned(v))}.`}
            />
            <StatTile
              label="Panel alone (auto-decided)"
              value={fmtSigned(auto?.difference.value)}
              help={`The difference on the cells the panel decides without review (${fmtInterval(auto?.difference, (v) => fmtSigned(v))}).`}
            />
            <StatTile
              label="Review queue"
              value={`${fmtInt(q.queued_cells)} cells`}
              help={`Cells whose calibrated judges differ by at least ${q.threshold} or have fewer than two judges, on ${fmtInt(q.queued_items)} replies.`}
            />
            <StatTile
              label="Error rate: queue vs rest"
              value={`${fmtPct(q.error_rate_queued)} / ${fmtPct(q.error_rate_rest)}`}
              help={`Share of test cells where the panel differs from the expert consensus, inside and outside the queue. The queue holds ${fmtPct(q.errors_caught)} of all panel errors.`}
            />
          </div>
          <ul className="space-y-1.5" aria-label="Acceptance criteria">
            <Check ok={acc.swap_checked_every_pair}>
              Every pair was judged in both orders; an answer that flips with the order counts as a
              tie.
            </Check>
            <Check ok={acc.disagreements_routed}>
              Every cell where the judges disagree is in the human review queue.
            </Check>
            <Check ok={acc.panel_kappa_reaches_experts}>
              The calibrated panel agrees with an individual expert at least as well as experts
              agree with each other ({fmtK(c?.panel_vs_experts.value)} vs{" "}
              {fmtK(c?.experts_vs_experts.value)}).
            </Check>
          </ul>
          {(run.notes ?? []).length > 0 && (
            <ul className="list-disc space-y-1 pl-5 text-xs text-muted-foreground">
              {(run.notes ?? []).map((n) => (
                <li key={n}>{n}</li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Each step&apos;s contribution</CardTitle>
          <CardDescription className="max-w-3xl">
            κ with an individual expert on the held-out test split. Length normalisation and
            self-preference exclusion remove biases; calibration maps each judge onto the
            experts&apos; scale, per criterion, using the calibration split only.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <AblationChart rows={run.ablation} />
        </CardContent>
      </Card>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>By criterion</CardTitle>
            <CardDescription>
              Calibrated panel against the experts, test split. α is ordinal Krippendorff&apos;s α
              among the judges&apos; raw scores.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="w-0 min-w-full overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Criterion</TableHead>
                    <TableHead className="text-right">Panel κ</TableHead>
                    <TableHead className="text-right">Experts κ</TableHead>
                    <TableHead className="text-right">Difference</TableHead>
                    <TableHead className="text-right">Judges α</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {run.criteria.map((cid) => {
                    const k = run.per_criterion[cid]
                    return (
                      <TableRow key={cid}>
                        <TableCell>{cid}</TableCell>
                        <TableCell className="text-right tabular-nums">
                          {fmtK(k?.panel_vs_experts.value)}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {fmtK(k?.experts_vs_experts.value)}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {fmtSigned(k?.difference.value)}{" "}
                          <span className="text-xs text-muted-foreground">
                            {fmtInterval(k?.difference, (v) => fmtSigned(v, 2))}
                          </span>
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {fmtK(run.judges_alpha_by_criterion[cid]?.value)}
                        </TableCell>
                      </TableRow>
                    )
                  })}
                  <TableRow>
                    <TableCell className="font-medium">all criteria</TableCell>
                    <TableCell className="text-right font-medium tabular-nums">
                      {fmtK(c?.panel_vs_experts.value)}
                    </TableCell>
                    <TableCell className="text-right font-medium tabular-nums">
                      {fmtK(c?.experts_vs_experts.value)}
                    </TableCell>
                    <TableCell className="text-right font-medium tabular-nums">
                      {fmtSigned(c?.difference.value)}
                    </TableCell>
                    <TableCell className="text-right font-medium tabular-nums">
                      {fmtK(run.judges_alpha?.value)}
                    </TableCell>
                  </TableRow>
                </TableBody>
              </Table>
            </div>
            <p className="mt-2 text-xs text-muted-foreground">
              Experts&apos; own ordinal α on the same replies: {fmtK(run.experts_alpha?.value)}.
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Calls and spend</CardTitle>
            <CardDescription>
              {run.budget_usd != null
                ? `Spent ${fmtUsd(run.spent_usd)} of a ${fmtUsd(run.budget_usd)} cap.`
                : "No live judge: nothing was spent."}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="w-0 min-w-full overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Judge</TableHead>
                    <TableHead className="text-right">Calls</TableHead>
                    <TableHead className="text-right">Failed</TableHead>
                    <TableHead className="text-right">Tokens in / out</TableHead>
                    <TableHead className="text-right">Cost</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {run.usage.map((u) => (
                    <TableRow key={u.judge}>
                      <TableCell className="font-mono text-xs">
                        {u.judge}
                        {u.simulated && (
                          <span className="ml-1.5 font-sans text-muted-foreground">
                            (simulated)
                          </span>
                        )}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{fmtInt(u.calls)}</TableCell>
                      <TableCell className="text-right tabular-nums">{fmtInt(u.failed)}</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {u.simulated
                          ? "—"
                          : `${fmtInt(u.input_tokens)} / ${fmtInt(u.output_tokens)}`}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {u.simulated ? "—" : fmtUsd(u.cost_usd)}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
            {run.failures.length > 0 && (
              <details className="text-sm">
                <summary className="cursor-pointer">
                  {fmtInt(run.failures.length)} failed calls
                </summary>
                <ul className="mt-2 space-y-1 text-xs">
                  {run.failures.slice(0, 50).map((f, i) => (
                    <li key={i}>
                      <span className="font-mono">{f.judge}</span> · {f.kind} · {f.target}:{" "}
                      <span className="text-muted-foreground">{f.detail}</span>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
