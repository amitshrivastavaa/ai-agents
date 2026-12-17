"use client"

import { ArrowRight } from "lucide-react"
import { useMemo } from "react"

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
import type {
  DmCluster,
  DmFeature,
  DmOverview,
  DmProposal,
  DmRound,
  DmStudyOut,
} from "@/lib/api/client"
import { formatPercent } from "@/lib/format"

import { ClusterStatus, DecisionBadge, fmtK, fmtSigned, SCALE } from "./primitives"

export function RoundsPanel({ study, overview }: { study: DmStudyOut; overview: DmOverview }) {
  const features = useMemo(
    () => Object.fromEntries(overview.features.map((f) => [f.id, f])),
    [overview.features],
  )
  if (study.rounds.length === 0) return null
  return (
    <div className="space-y-4">
      {study.rounds.map((r) => (
        <RoundCard key={r.index} round={r} features={features} />
      ))}
    </div>
  )
}

function RoundCard({ round, features }: { round: DmRound; features: Record<string, DmFeature> }) {
  const cov = round.coverage
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2">
          Round {round.index}
          <Badge variant="outline" className="font-mono">
            {round.rubric_version}
          </Badge>
          {round.next_version && (
            <>
              <ArrowRight className="size-4 text-muted-foreground" aria-label="becomes" />
              <Badge variant="outline" className="font-mono">
                {round.next_version}
              </Badge>
            </>
          )}
        </CardTitle>
        <CardDescription>
          {cov.disagreements} disagreements on the mining split; {cov.in_actionable} (
          {formatPercent(cov.actionable_share)}) in actionable clusters, {cov.in_contested} in
          contested ones, {cov.in_small} in clusters too small to act on.{" "}
          {round.adopted.length
            ? `Adopted: ${round.adopted.join(", ")}.`
            : "Nothing adopted, so the study stopped here."}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        <section className="space-y-2">
          <h4 className="text-sm font-medium">Mining split, by criterion</h4>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Criterion</TableHead>
                <TableHead className="text-right">Cells</TableHead>
                <TableHead className="text-right">Too lenient</TableHead>
                <TableHead className="text-right">Too strict</TableHead>
                <TableHead className="text-right">Experts split</TableHead>
                <TableHead className="text-right">Disagreement</TableHead>
                <TableHead className="text-right">κ</TableHead>
                <TableHead className="text-right">Experts&apos; α</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {round.stats.map((s) => (
                <TableRow key={s.criterion}>
                  <TableCell>{s.criterion}</TableCell>
                  <TableCell className="text-right tabular-nums">{s.cells}</TableCell>
                  <TableCell className="text-right tabular-nums">{s.judge_lenient}</TableCell>
                  <TableCell className="text-right tabular-nums">{s.judge_strict}</TableCell>
                  <TableCell className="text-right tabular-nums">{s.humans_split}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatPercent(s.disagreement_rate.value)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{fmtK(s.kappa?.value)}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {fmtK(s.human_alpha?.value)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </section>
        <section className="space-y-2">
          <h4 className="text-sm font-medium">Clusters</h4>
          {round.clusters.length === 0 ? (
            <p className="text-sm text-muted-foreground">No disagreements left to cluster.</p>
          ) : (
            <ClusterTable clusters={round.clusters} features={features} />
          )}
        </section>
        {round.proposals.length > 0 && (
          <section className="space-y-2">
            <h4 className="text-sm font-medium">Proposed revisions</h4>
            <div className="space-y-3">
              {round.proposals.map((p) => (
                <ProposalCard key={p.id} proposal={p} />
              ))}
            </div>
          </section>
        )}
      </CardContent>
    </Card>
  )
}

function ClusterTable({
  clusters,
  features,
}: {
  clusters: readonly DmCluster[]
  features: Record<string, DmFeature>
}) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Cluster</TableHead>
          <TableHead>Status</TableHead>
          <TableHead className="text-right">Size</TableHead>
          <TableHead>Judge → experts</TableHead>
          <TableHead>What the replies share</TableHead>
          <TableHead>Experts&apos; words</TableHead>
          <TableHead className="text-right">Expert pairwise</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {clusters.map((c) => (
          <TableRow key={c.id} className="align-top">
            <TableCell className="font-mono text-xs">{c.id}</TableCell>
            <TableCell>
              <ClusterStatus status={c.status} />
            </TableCell>
            <TableCell className="text-right tabular-nums">
              {c.size}
              <div className="text-[11px] text-muted-foreground">
                {formatPercent(c.share)} of its kind
              </div>
            </TableCell>
            <TableCell className="text-xs whitespace-nowrap">
              {SCALE[c.judge_score]} → {SCALE[c.target_score]}
            </TableCell>
            <TableCell className="max-w-md text-xs whitespace-normal">
              {(c.signature ?? []).slice(0, 3).map((g) => {
                const f = features[g.feature]
                const text = f ? (g.value ? f.yes : f.no) : `${g.feature} = ${String(g.value)}`
                return (
                  <div key={`${g.feature}-${String(g.value)}`}>
                    {text}{" "}
                    <span className="text-muted-foreground tabular-nums">
                      ({formatPercent(g.in_cluster)} vs {formatPercent(g.in_contrast)})
                    </span>
                  </div>
                )
              })}
            </TableCell>
            <TableCell className="max-w-56 text-xs whitespace-normal text-muted-foreground">
              {(c.terms ?? []).slice(0, 5).join(", ") || "–"}
            </TableCell>
            <TableCell className="text-right tabular-nums">
              {c.human_pairwise == null ? "–" : formatPercent(c.human_pairwise)}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

export function ProposalCard({ proposal: p }: { proposal: DmProposal }) {
  const ev = p.evaluation
  return (
    <div className="space-y-2 rounded-md border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-sm">{p.id}</span>
        <DecisionBadge decision={p.decision ?? "no_rule"} />
        <span className="text-xs text-muted-foreground">
          from <span className="font-mono">{p.cluster_id}</span> · {p.drafter}
        </span>
      </div>
      {p.summary.length > 0 && (
        <ul className="list-disc space-y-0.5 pl-5 text-sm">
          {p.summary.map((s) => (
            <li key={s}>{s}</li>
          ))}
        </ul>
      )}
      <p className="text-xs text-muted-foreground">{p.rationale}</p>
      <div className="grid gap-2 text-xs sm:grid-cols-2">
        <div className="rounded bg-muted/50 p-2">
          <div className="text-muted-foreground">Fitted on mining</div>
          <div className="tabular-nums">
            κ {fmtK(p.mining_kappa_before)} → {fmtK(p.mining_kappa_after)}
          </div>
        </div>
        <div className="rounded bg-muted/50 p-2">
          <div className="text-muted-foreground">
            Gated on {ev ? `${ev.split} (n = ${ev.n})` : "validation"}
          </div>
          {ev ? (
            <div className="tabular-nums">
              κ {fmtK(ev.kappa_before)} → {fmtK(ev.kappa_after)} · lift {fmtSigned(ev.lift.value)} [
              {fmtSigned(ev.lift.lower)}, {fmtSigned(ev.lift.upper)}] · {ev.fixed} fixed,{" "}
              {ev.broken} broken
              {Object.keys(ev.others ?? {}).length > 0 && (
                <div className="text-muted-foreground">
                  Other criteria:{" "}
                  {Object.entries(ev.others ?? {})
                    .map(([k, v]) => `${k} ${fmtSigned(v)}`)
                    .join(", ")}
                </div>
              )}
            </div>
          ) : (
            <div className="text-muted-foreground">not gated</div>
          )}
        </div>
      </div>
      <p className="text-sm">
        <span className="text-muted-foreground">Decision: </span>
        {p.reason}
      </p>
    </div>
  )
}
