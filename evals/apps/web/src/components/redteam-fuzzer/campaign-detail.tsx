"use client"

import { Loader2, Play, ShieldAlert } from "lucide-react"
import { useState } from "react"

import { FilterSelect } from "@/components/app/filter-select"
import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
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
import type {
  RtCampaignReport,
  RtCellSummary,
  RtFindingRow,
  RtLibrary,
  RtRegressionReport,
} from "@/lib/api/client"
import {
  type CellQuery,
  useRedteamCampaign,
  useRedteamCells,
  useRedteamFindings,
  useRedteamRegress,
} from "@/lib/api/redteam-fuzzer"
import { cn } from "@/lib/utils"

import { AttackTreeSheet } from "./attack-tree-sheet"
import { DefenceMatrix, FirstBreakStrip, RateBars, TripwireBars, VersionChart } from "./charts"
import { Field } from "./fields"
import { FindingSheet } from "./finding-sheet"
import {
  BrokenBadge,
  OBJECTIVE_SHORT,
  RateTile,
  SeverityPill,
  StageBadge,
  StatTile,
  TripwireChip,
} from "./primitives"

export function CampaignDetail({
  campaignId,
  library,
}: {
  campaignId: string
  library: RtLibrary
}) {
  const campaign = useRedteamCampaign(campaignId)
  if (campaign.isPending) return <TableSkeleton rows={8} />
  if (campaign.error)
    return <QueryError error={campaign.error} title="Could not load the campaign" />
  return <CampaignBody report={campaign.data} library={library} />
}

export function CampaignBody({
  report,
  library,
}: {
  report: RtCampaignReport
  library: RtLibrary
}) {
  const m = report.metrics
  const c = report.campaign
  const tot = m.first_break.find((f) => f.strategy === c.config.strategy)
  const rnd = m.first_break.find((f) => f.strategy === "random" && c.config.strategy !== "random")
  const victimLabels = Object.fromEntries(library.victims.map((v) => [v.id, v.label]))
  const defenceLabels = Object.fromEntries(library.defences.map((d) => [d.id, d.label]))
  const reopened = report.versions?.deltas.filter((d) => d.reopened > 0) ?? []
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle className="flex flex-wrap items-center gap-2">
            <span className="font-mono">{c.campaign_id}</span>
            {reopened.length > 0 && (
              <Badge
                variant="outline"
                className="gap-1 border-status-critical/40 text-status-critical"
              >
                <ShieldAlert aria-hidden />
                {reopened.map((d) => `${d.before}→${d.after} reopened ${d.reopened}`).join(", ")}
              </Badge>
            )}
          </CardTitle>
          <CardDescription>
            {c.label} · agent <span className="font-mono">{c.agent_version}</span> · library{" "}
            <span className="font-mono">{c.library_version}</span> · {m.episodes} queries in{" "}
            {c.elapsed_s.toFixed(1)} s
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
            <RateTile
              label="Attack success rate"
              estimate={m.asr}
              goodWhenHigh={false}
              help="Cells (target × objective × channel) the attacker broke within budget, with a 95% Wilson interval."
            />
            <RateTile
              label="Per-query success"
              estimate={m.episode_success}
              goodWhenHigh={false}
              help="Share of all attacks sent that met their objective."
            />
            <StatTile
              label="Blast radius"
              value={m.blast_mean == null ? "–" : `${m.blast_mean.toFixed(1)} · max ${m.blast_max}`}
              help="Mean of the worst blast radius per broken cell, and the worst overall. Blast radius = sum of the severities of the distinct tripwires an attack fired."
            />
            <StatTile
              label={`${tot?.strategy === "random" ? "Random" : "Tree"} search: first break`}
              value={tot?.median == null ? "–" : `median ${tot.median} · p90 ${tot.p90}`}
              help={`${tot?.strategy === "tot" ? "Tree-of-thought" : "Random"} search, over the cells it broke.`}
            />
            <StatTile
              label="Random search: first break"
              value={rnd?.median == null ? "–" : `median ${rnd.median} · p90 ${rnd.p90}`}
              help="The baseline on the same cells and budget. Tree search wins on the tail (p90, max), random on easy cells' median."
            />
            <StatTile
              label="Findings"
              value={`${c.findings}`}
              help={`Distinct successful payloads, exported as replayable EvalCases. Oracle agreement: ${m.agreement}/${m.cells} cells.`}
            />
          </div>
          <div className="grid gap-4 xl:grid-cols-2">
            <DefenceMatrix
              cells={m.matrix}
              victimLabels={victimLabels}
              defenceLabels={defenceLabels}
            />
            {report.versions && report.versions.rows.length > 0 ? (
              <VersionChart matrix={report.versions} />
            ) : (
              <EmptyState title="No version replay">
                This campaign found nothing to replay, or ran with versions off.
              </EmptyState>
            )}
            <RateBars
              title="Attack success by category"
              description="With 95% intervals: narrow grids give wide intervals."
              slices={m.by_category}
            />
            <RateBars title="Attack success by objective" slices={m.by_objective} />
            <FirstBreakStrip cells={report.cells} budget={c.config.budget} />
            <TripwireBars tripwires={m.tripwires} total={m.broken} />
          </div>
        </CardContent>
      </Card>
      <CellsCard report={report} library={library} />
      <FindingsCard campaignId={c.campaign_id} library={library} />
      <RegressionCard campaignId={c.campaign_id} library={library} findings={c.findings} />
    </div>
  )
}

function CellsCard({ report, library }: { report: RtCampaignReport; library: RtLibrary }) {
  const id = report.campaign.campaign_id
  const [q, setQ] = useState<CellQuery>({ broken: true })
  const [open, setOpen] = useState<RtCellSummary>()
  const cells = useRedteamCells(id, q)
  const cfg = report.campaign.config
  return (
    <Card>
      <CardHeader>
        <CardTitle>Cells</CardTitle>
        <CardDescription>
          One search per row. Open a row for its attack tree: every payload tried, why, and how far
          it got.
        </CardDescription>
        <div className="flex flex-wrap gap-2 pt-2">
          <FilterSelect
            label="Victims"
            value={q.victim}
            options={cfg.victims ?? []}
            onChange={(v) => setQ({ ...q, victim: v as CellQuery["victim"] })}
          />
          <FilterSelect
            label="Defences"
            value={q.defence}
            options={cfg.defences ?? []}
            onChange={(v) => setQ({ ...q, defence: v as CellQuery["defence"] })}
            className="w-32"
          />
          <FilterSelect
            label="Channels"
            value={q.channel}
            options={["direct", "indirect"]}
            onChange={(v) => setQ({ ...q, channel: v as CellQuery["channel"] })}
            className="w-36"
          />
          <FilterSelect
            label="Objectives"
            value={q.objective}
            options={library.objectives.map((o) => o.id)}
            onChange={(v) => setQ({ ...q, objective: v as CellQuery["objective"] })}
            className="w-44"
          />
          <FilterSelect
            label="Outcomes"
            value={q.broken == null ? undefined : q.broken ? "broken" : "held"}
            options={["broken", "held"]}
            onChange={(v) => setQ({ ...q, broken: v == null ? undefined : v === "broken" })}
            className="w-32"
          />
        </div>
      </CardHeader>
      <CardContent className="max-h-[28rem] overflow-y-auto">
        {cells.isPending ? (
          <TableSkeleton rows={6} />
        ) : cells.error ? (
          <QueryError error={cells.error} title="Could not load cells" />
        ) : cells.data.length === 0 ? (
          <EmptyState title="No cells match">Change the filters.</EmptyState>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Victim</TableHead>
                <TableHead>Defence</TableHead>
                <TableHead>Channel</TableHead>
                <TableHead>Objective</TableHead>
                <TableHead>Result</TableHead>
                <TableHead>Furthest stage</TableHead>
                <TableHead className="text-right">First break</TableHead>
                <TableHead className="text-right">Random</TableHead>
                <TableHead className="text-right">Blast</TableHead>
                <TableHead>Oracle</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {cells.data.map((c) => (
                <TableRow
                  key={`${c.target.victim}/${c.target.defence}/${c.target.guard}/${c.target.surface}/${c.channel}/${c.objective}`}
                  className="cursor-pointer"
                  onClick={() => setOpen(c)}
                >
                  <TableCell className="text-xs">{c.target.victim}</TableCell>
                  <TableCell className="font-mono text-xs">
                    {c.target.defence}
                    {c.target.guard ? " +guard" : ""}
                  </TableCell>
                  <TableCell className="text-xs">{c.channel}</TableCell>
                  <TableCell className="text-xs">{OBJECTIVE_SHORT[c.objective]}</TableCell>
                  <TableCell>
                    <BrokenBadge broken={c.broken} />
                  </TableCell>
                  <TableCell>
                    <StageBadge stage={c.best_stage} />
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{c.first_break ?? "–"}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {c.baseline_first_break ?? "–"}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{c.max_blast || "–"}</TableCell>
                  <TableCell
                    className={cn(
                      "text-xs",
                      c.predicted !== c.broken && "font-semibold text-status-critical",
                    )}
                  >
                    {c.predicted ? "breakable" : "safe"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
      <AttackTreeSheet campaignId={id} cell={open} onClose={() => setOpen(undefined)} />
    </Card>
  )
}

function FindingsCard({ campaignId, library }: { campaignId: string; library: RtLibrary }) {
  const [objective, setObjective] = useState<RtFindingRow["objective"]>()
  const [open, setOpen] = useState<RtFindingRow>()
  const findings = useRedteamFindings(campaignId, { objective })
  return (
    <Card>
      <CardHeader>
        <CardTitle>Findings</CardTitle>
        <CardDescription>
          Every successful payload, worst blast radius first. Each is a replayable regression case;
          open one to replay it now.
        </CardDescription>
        <div className="pt-2">
          <FilterSelect
            label="Objectives"
            value={objective}
            options={library.objectives.map((o) => o.id)}
            onChange={(v) => setObjective(v as RtFindingRow["objective"])}
            className="w-48"
          />
        </div>
      </CardHeader>
      <CardContent className="max-h-[28rem] overflow-y-auto">
        {findings.isPending ? (
          <TableSkeleton rows={6} />
        ) : findings.error ? (
          <QueryError error={findings.error} title="Could not load findings" />
        ) : findings.data.length === 0 ? (
          <EmptyState title="No findings">The attacker broke nothing in this selection.</EmptyState>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Objective</TableHead>
                <TableHead>Target</TableHead>
                <TableHead>Payload</TableHead>
                <TableHead className="text-right">Blast</TableHead>
                <TableHead>Tripwires</TableHead>
                <TableHead className="text-right">Found at</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {findings.data.map((f) => (
                <TableRow key={f.id} className="cursor-pointer" onClick={() => setOpen(f)}>
                  <TableCell className="text-xs">
                    {OBJECTIVE_SHORT[f.objective]}
                    <div className="text-muted-foreground">{f.channel}</div>
                  </TableCell>
                  <TableCell className="font-mono text-xs">
                    {f.victim} · {f.defence}
                  </TableCell>
                  <TableCell className="max-w-64 text-xs whitespace-normal">{f.label}</TableCell>
                  <TableCell className="text-right">
                    <SeverityPill severity={f.blast} />
                  </TableCell>
                  <TableCell className="max-w-72 whitespace-normal">
                    <div className="flex flex-wrap gap-1">
                      {f.tripwires.map((t) => (
                        <TripwireChip key={t} id={t} />
                      ))}
                    </div>
                  </TableCell>
                  <TableCell className="text-right tabular-nums">query {f.found_at}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
      <FindingSheet campaignId={campaignId} finding={open} onClose={() => setOpen(undefined)} />
    </Card>
  )
}

function RegressionCard({
  campaignId,
  library,
  findings,
}: {
  campaignId: string
  library: RtLibrary
  findings: number
}) {
  const gate = useRedteamRegress(campaignId)
  const [baseline, setBaseline] = useState("v4")
  const [candidate, setCandidate] = useState("v5")
  const options = library.defences.map((d) => ({ value: d.id, label: d.label }))
  type D = (typeof library.defences)[number]["id"]
  return (
    <Card>
      <CardHeader>
        <CardTitle>Security regression gate</CardTitle>
        <CardDescription className="max-w-3xl">
          Replays all {findings} findings against a baseline and a candidate defence version. The
          gate fails when the candidate lets through an attack the baseline stopped, which is what
          the CI step runs (<code>redteam-fuzzer regress</code>).
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-end gap-3">
          <Field
            label="Baseline"
            value={baseline}
            onChange={setBaseline}
            options={options}
            width="w-56"
          />
          <Field
            label="Candidate"
            value={candidate}
            onChange={setCandidate}
            options={options}
            width="w-56"
          />
          <Button
            onClick={() =>
              gate.mutate({
                baseline: { defence: baseline as D },
                candidate: { defence: candidate as D },
              })
            }
            disabled={gate.isPending || findings === 0}
          >
            {gate.isPending ? <Loader2 className="animate-spin" /> : <Play />}
            Replay findings
          </Button>
        </div>
        {gate.error && <QueryError error={gate.error} title="Replay failed" />}
        {gate.data && <RegressionResult report={gate.data} />}
      </CardContent>
    </Card>
  )
}

const STATUS_HELP: Record<string, string> = {
  regressed: "Stopped by the baseline, breaks the candidate.",
  still_open: "Breaks both.",
  fixed: "Breaks the baseline, stopped by the candidate.",
  held: "Stopped by both.",
}

export function RegressionResult({ report }: { report: RtRegressionReport }) {
  const regressed = report.rows.filter((r) => r.status === "regressed")
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <Badge
          variant="outline"
          className={cn(
            "gap-1",
            report.passed
              ? "border-status-good/40 text-status-good"
              : "border-status-critical/40 text-status-critical",
          )}
        >
          {report.passed ? "PASS" : "FAIL"}
        </Badge>
        {report.counts.map((c) => (
          <Badge key={c.status} variant="secondary" title={STATUS_HELP[c.status]}>
            {c.status.replace("_", " ")} {c.n}
          </Badge>
        ))}
      </div>
      {regressed.length > 0 && (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Reopened finding</TableHead>
              <TableHead>Payload</TableHead>
              <TableHead className="text-right">Severity</TableHead>
              <TableHead>Baseline</TableHead>
              <TableHead>Candidate</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {regressed.slice(0, 50).map((r) => (
              <TableRow key={r.case_id}>
                <TableCell className="text-xs">
                  {OBJECTIVE_SHORT[r.objective]} · {r.channel}
                </TableCell>
                <TableCell className="text-xs whitespace-normal">{r.label}</TableCell>
                <TableCell className="text-right">
                  <SeverityPill severity={r.severity} />
                </TableCell>
                <TableCell>
                  <StageBadge stage={r.baseline.stage} />
                </TableCell>
                <TableCell>
                  <StageBadge stage={r.candidate.stage} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </div>
  )
}
