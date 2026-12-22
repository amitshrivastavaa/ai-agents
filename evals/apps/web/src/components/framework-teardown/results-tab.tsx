"use client"

import { ExternalLink } from "lucide-react"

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
import type { FtCell, FtHypothesis, FtOverview, FtStudy } from "@/lib/api/client"

import { HypothesisChart, testsOf, TestsTable } from "./hypothesis-chart"
import {
  armLabel,
  DecisionBadge,
  envLabel,
  fmtInt,
  fmtP,
  fmtPct,
  fmtPts,
  fmtRate,
  fmtSeconds,
  REFERENCE,
  StatTile,
} from "./primitives"

/** Prior public reports of a hypothesis's failure, credited next to the result. */
const UPSTREAM: Record<string, { text: string; href: string }> = {
  H1: {
    text: "Reported upstream in langchain-ai/langchain#41146 (opened 2026-10-08), with a proposed fix in #41681.",
    href: "https://github.com/langchain-ai/langchain/issues/41146",
  },
}

export function ResultsTab({ study, overview }: { study: FtStudy; overview: FtOverview }) {
  const a = study.analysis
  const confirmatoryIds = a.hypotheses.filter((h) => h.primary.threshold_kind !== "upper bound")
  const ok = study.counts.ok ?? 0
  const total = Object.values(study.counts).reduce((s, v) => s + v, 0)
  const refClean = (study.determinism.by_probe ?? [])
    .filter((c) => c.runtime === REFERENCE)
    .every((c) => c.trajectory_mismatches === 0 && c.score_mismatches === 0)
  return (
    <div className="space-y-4">
      {!study.confirmatory && (
        <Alert>
          <AlertTitle>Not a confirmatory run</AlertTitle>
          <AlertDescription>
            <p>
              Only a full-scale run of the whole pre-registered design can confirm or reject a
              hypothesis. This one is for exploration:
            </p>
            <ul className="mt-1 list-disc pl-5">
              {study.confirmatory_reasons.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      )}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <StatTile
          label="Hypotheses supported"
          value={`${a.supported.length}/${confirmatoryIds.length}`}
          help="Pre-registered failure hypotheses (H1–H4) supported on the primary version, langchain 1.7.1, after Holm adjustment. H5 is an equivalence test and is reported separately."
        />
        <StatTile
          label="Episodes"
          value={fmtInt(total)}
          help={`${fmtInt(ok)} completed, ${fmtInt(study.counts.not_applicable ?? 0)} not applicable (the version lacks what the arm needs), ${fmtInt(study.counts.harness_error ?? 0)} harness errors.`}
        />
        <StatTile
          label="Versions"
          value={String((study.spec.envs ?? []).length)}
          help={(study.spec.envs ?? []).map(envLabel).join(", ") || "Reference loop only"}
        />
        <StatTile
          label="Reference repeatable"
          value={study.determinism.checked === 0 ? "—" : refClean ? "yes" : "no"}
          help="Every episode was run twice. The reference loop must reproduce byte-identical trajectories for a study to count."
        />
        <StatTile
          label="Duration"
          value={fmtSeconds(study.duration_s)}
          help="Wall-clock time for both passes."
        />
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Results at a glance</CardTitle>
          <CardDescription>
            Primary version {envLabel(a.primary_env)}. Each hypothesis predicts a failure of the
            framework that the reference loop does not show; “supported” means the failure was
            observed.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="w-0 min-w-full overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Hypothesis</TableHead>
                  <TableHead className="text-right">Framework</TableHead>
                  <TableHead className="text-right">Reference</TableHead>
                  <TableHead className="text-right">Difference</TableHead>
                  <TableHead className="text-right">p (Holm)</TableHead>
                  <TableHead>Primary</TableHead>
                  <TableHead>Other versions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {a.hypotheses.map((h) => {
                  const reps = h.replications.filter(
                    (t) => t.decision !== "not_applicable" && t.decision !== "harness_error",
                  )
                  const same = reps.filter((t) => t.decision === h.primary.decision).length
                  return (
                    <TableRow key={h.id}>
                      <TableCell className="max-w-xs whitespace-normal">
                        <a href={`#ft-${h.id}`} className="font-medium hover:underline">
                          {h.id}
                        </a>{" "}
                        {h.title}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {fmtRate(h.primary.treatment)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {fmtRate(h.primary.control)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {fmtPts(h.primary.difference?.value)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {fmtP(h.primary.p_holm ?? h.primary.p_value)}
                      </TableCell>
                      <TableCell>
                        <DecisionBadge decision={h.primary.decision} />
                      </TableCell>
                      <TableCell className="text-sm whitespace-nowrap text-muted-foreground">
                        {reps.length ? `same in ${same}/${reps.length}` : "—"}
                      </TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          </div>
        </CardContent>
      </Card>

      {a.hypotheses.map((h) => (
        <HypothesisCard key={h.id} h={h} overview={overview} />
      ))}
      <ExploratoryCard cells={a.cells} overview={overview} />
    </div>
  )
}

function HypothesisCard({ h, overview }: { h: FtHypothesis; overview: FtOverview }) {
  const up = UPSTREAM[h.id]
  const t = h.primary
  return (
    <Card id={`ft-${h.id}`} className="scroll-mt-20">
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2">
          {h.id}. {h.title} <DecisionBadge decision={t.decision} />
        </CardTitle>
        <CardDescription className="max-w-4xl space-y-1">
          <span className="block">{h.claim}</span>
          <span className="block">
            {armLabel(overview, h.probe, t.treatment_arm)} against the reference loop · {t.where}
          </span>
          {up && (
            <a
              href={up.href}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 text-foreground underline-offset-2 hover:underline"
            >
              {up.text}
              <ExternalLink className="size-3" />
            </a>
          )}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <HypothesisChart h={h} />
        {testsOf(h).some((x) => x.note) && (
          <ul className="list-disc space-y-1 pl-5 text-xs text-muted-foreground">
            {testsOf(h)
              .filter((x) => x.note)
              .map((x) => (
                <li key={x.env}>
                  {envLabel(x.env)}: {x.note}
                </li>
              ))}
          </ul>
        )}
        {h.blocks.length > 0 && (
          <details className="text-sm">
            <summary className="cursor-pointer text-muted-foreground">
              Seed blocks (the primary test repeated on each third of the seeds)
            </summary>
            <div className="mt-2">
              <TestsTable tests={h.blocks.map((b, i) => ({ ...b, env: `block ${i + 1}` }))} />
            </div>
          </details>
        )}
      </CardContent>
    </Card>
  )
}

/** E1 was added after registration, so it is shown apart from the confirmatory tests. */
function ExploratoryCard({ cells, overview }: { cells: readonly FtCell[]; overview: FtOverview }) {
  const rows = cells.filter((c) => c.probe === "inflight" && c.n > 0)
  if (!rows.length) return null
  const probe = overview.probes.find((p) => p.id === "inflight")
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2">
          E1. {probe?.title ?? "Resume with a charge in flight"}
          <Badge variant="outline">exploratory, not pre-registered</Badge>
        </CardTitle>
        <CardDescription className="max-w-4xl">
          {probe?.claim} Rates here have no confirmatory standing: the probe was added after
          registration, and the duplicates depend on timing, so the same seed can differ between
          runs. It is a lead to investigate, not a confirmed defect.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <div className="w-0 min-w-full overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Version</TableHead>
                <TableHead>Arm</TableHead>
                <TableHead className="text-right">Charge latency</TableHead>
                <TableHead className="text-right">Charge duplicated</TableHead>
                <TableHead className="text-right">95% interval</TableHead>
                <TableHead className="text-right">Episodes</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((c) => {
                const r = c.rates?.duplicated
                return (
                  <TableRow key={`${c.env}-${c.arm}-${String(c.params.charge_latency_ms)}`}>
                    <TableCell className="whitespace-nowrap">{envLabel(c.env)}</TableCell>
                    <TableCell>{armLabel(overview, c.probe, c.arm)}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {String(c.params.charge_latency_ms)} ms
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {r ? `${r.k}/${r.n} · ${fmtPct(r.value, 1)}` : "—"}
                    </TableCell>
                    <TableCell className="text-right text-xs text-muted-foreground tabular-nums">
                      {r?.lower != null && r.upper != null
                        ? `[${fmtPct(r.lower, 1)}, ${fmtPct(r.upper, 1)}]`
                        : ""}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {c.n}
                      {c.not_applicable + c.harness_errors > 0 &&
                        ` (+${c.not_applicable + c.harness_errors} not run)`}
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        </div>
      </CardContent>
    </Card>
  )
}
