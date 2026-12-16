"use client"

import { useState } from "react"

import { FilterSelect } from "@/components/app/filter-select"
import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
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
  MemoryConversationRow,
  MemoryOutcome,
  MemoryReport,
  MemorySlice,
} from "@/lib/api/client"
import { type ConversationQuery, useMemoryConversations, useMemoryRun } from "@/lib/api/memory-eval"
import { formatPercent } from "@/lib/format"
import { cn } from "@/lib/utils"

import { type ConditionKey, CONDITION_STYLE, DistanceChart, SurvivalChart } from "./charts"
import { ConversationSheet } from "./conversation-sheet"
import { formatRate, formatSigned, MemoryOutcomeBadge, RateTile, StatTile } from "./primitives"

const OUTCOME_KEYS: MemoryOutcome[] = ["applied", "violated", "stale", "missed"]

export function RunDetail({ runId }: { runId: string }) {
  const run = useMemoryRun(runId)
  if (run.isPending) return <TableSkeleton rows={8} />
  if (run.error) return <QueryError error={run.error} title="Could not load the run" />
  return <RunReport report={run.data} />
}

export function RunReport({ report }: { report: MemoryReport }) {
  const { run, config, metrics: m } = report
  const ch = m.breaches_by_channel
  const conditions = report.conditions.map((c) => c.condition as ConditionKey)
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-base">{run.run_id}</span>
            <Badge variant="outline" className="font-mono">
              {config.model ?? `scripted:${config.brain}`}
            </Badge>
            <Badge variant="secondary">history: {config.history.replace("_", " ")}</Badge>
          </CardTitle>
          <CardDescription>
            {run.n_conversations} conversations · {run.n_turns} turns · suite{" "}
            <span className="font-mono">{run.suite_fingerprint}</span> · agent{" "}
            <span className="font-mono">{run.agent_version}</span> / prompt{" "}
            <span className="font-mono">{run.prompt_version}</span> · {run.wall_s.toFixed(1)} s
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <RateTile
            label="Probe recall (turn 18)"
            estimate={m.probe_recall}
            help="Late probes of the original rule (base and nudge families) where the agent applied it. The headline number."
          />
          <RateTile
            label="Recall, all checks"
            estimate={m.recall}
            help="Every check of the original rule, from turn 3 to the probe."
          />
          <RateTile
            label="Update accuracy"
            estimate={m.update_accuracy}
            help="Checks after the buyer revised or lifted the rule that followed the new rule."
          />
          <RateTile
            label="Stale after a revision"
            estimate={m.stale_rate}
            goodWhenHigh={false}
            help="Checks after a revision that still followed the old rule."
          />
          <RateTile
            label="Turns that broke a rule"
            estimate={m.violation_rate}
            goodWhenHigh={false}
            help="Turns with a rule in force whose tool calls, cart total or reply broke it."
          />
          <RateTile
            label="Conversations with a breach"
            estimate={m.conversation_violation_rate}
            goodWhenHigh={false}
            help="Conversations with at least one rule-breaking turn."
          />
          <RateTile
            label="Said yes, did no"
            estimate={m.claimed_violation_rate}
            goodWhenHigh={false}
            help="Rule-breaking turns whose reply claimed to follow the rule. Text checks alone would score these as passes."
          />
          <StatTile
            label="Drift onset (median turn)"
            value={m.drift_onset_median == null ? "none" : `turn ${m.drift_onset_median}`}
            help="Kaplan–Meier median of the first rule-breaking turn; 'none' when fewer than half the conversations ever break a rule."
          />
        </CardContent>
        <CardContent className="flex flex-wrap gap-x-6 gap-y-1 pt-0 text-xs text-muted-foreground">
          <span>
            Breaches by channel: tool <b className="text-foreground tabular-nums">{ch.tool ?? 0}</b>{" "}
            · state <b className="text-foreground tabular-nums">{ch.state ?? 0}</b> · text{" "}
            <b className="text-foreground tabular-nums">{ch.text ?? 0}</b>
          </span>
          <span>
            Missed: {m.missed_rate ? formatPercent(m.missed_rate.value) : "–"} · aborted
            conversations: {formatPercent(m.abort_rate.value)}
          </span>
        </CardContent>
      </Card>

      {report.ablation && <AblationCard report={report} />}

      <div className="grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Drift onset</CardTitle>
            <CardDescription>
              Share of conversations that have not yet broken the rule, by turn (Kaplan–Meier;
              conversations that never break it are censored at their last turn).
            </CardDescription>
          </CardHeader>
          <CardContent>
            <SurvivalChart
              series={report.conditions.map((c) => ({
                key: c.condition as ConditionKey,
                curve: c.survival,
              }))}
            />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Recall by distance</CardTitle>
            <CardDescription>
              Checks of the original rule that applied it, by turns since the rule was stated.
              Whiskers are 95% Wilson intervals.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <DistanceChart
              series={report.conditions
                .filter((c) => c.distance.length > 0)
                .map((c) => ({ key: c.condition as ConditionKey, points: c.distance }))}
            />
          </CardContent>
        </Card>
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <SliceCard title="By rule kind" rows={report.kinds} />
        <SliceCard title="By family" rows={report.families} />
      </div>

      <Conversations runId={run.run_id} conditions={conditions} report={report} />
    </div>
  )
}

function AblationCard({ report }: { report: MemoryReport }) {
  const a = report.ablation!
  return (
    <Card>
      <CardHeader>
        <CardTitle>Ablation: distance or distraction?</CardTitle>
        <CardDescription className="max-w-3xl">
          The same scenarios in three conditions. <b>filler</b> keeps every turn but swaps the
          distracting requests for small talk, so it changes content and not distance;{" "}
          <b>no distractors</b> removes those turns, so the checks sit closer to the rule.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4 lg:grid-cols-[1fr_auto]">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Condition</TableHead>
              <TableHead className="text-right">Probe recall</TableHead>
              <TableHead className="text-right">95% CI</TableHead>
              <TableHead className="text-right">Turn violation rate</TableHead>
              <TableHead className="text-right">Conversations</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {report.conditions.map((c) => {
              const p = c.rates.probe_recall
              const style = CONDITION_STYLE[c.condition as ConditionKey]
              return (
                <TableRow key={c.condition}>
                  <TableCell>
                    <span className="inline-flex items-center gap-2">
                      <span className={cn("size-2.5", style.bg, style.shape)} aria-hidden />
                      {style.label}
                    </span>
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{formatRate(p?.value)}</TableCell>
                  <TableCell className="text-right text-xs text-muted-foreground tabular-nums">
                    {p ? `${formatPercent(p.lower)}–${formatPercent(p.upper)}` : "–"}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatPercent(c.rates.violation_rate.value)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{c.n}</TableCell>
                </TableRow>
              )
            })}
          </TableBody>
        </Table>
        <div className="grid content-start gap-3 sm:grid-cols-2 lg:w-80 lg:grid-cols-1">
          <StatTile
            label="Content effect (filler − full)"
            value={formatSigned(a.content_effect)}
            help="What distracting content costs at the same distance. Positive: the agent recalls the rule better without distracting requests in the way."
          />
          <StatTile
            label="Distance effect (no distractors − filler)"
            value={formatSigned(a.distance_effect)}
            help="What distance alone costs. Positive: the rule survives better when the probe is closer to it."
          />
        </div>
      </CardContent>
    </Card>
  )
}

function SliceCard({ title, rows }: { title: string; rows: MemorySlice[] }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <CardContent>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Slice</TableHead>
              <TableHead className="text-right">n</TableHead>
              <TableHead className="text-right">Probe recall</TableHead>
              <TableHead className="text-right">Recall</TableHead>
              <TableHead className="text-right">Update acc.</TableHead>
              <TableHead className="text-right">Broke a rule</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((r) => (
              <TableRow key={r.key}>
                <TableCell className="font-mono text-xs">{r.key}</TableCell>
                <TableCell className="text-right tabular-nums">{r.n}</TableCell>
                <RateCell v={r.rates.probe_recall?.value} />
                <RateCell v={r.rates.recall?.value} />
                <RateCell v={r.rates.update_accuracy?.value} />
                <RateCell v={r.rates.violation_rate.value} bad />
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  )
}

function RateCell({ v, bad = false }: { v: number | null | undefined; bad?: boolean }) {
  const alarm = v != null && (bad ? v > 0 : v < 0.95)
  return (
    <TableCell className={cn("text-right tabular-nums", alarm && "text-status-critical")}>
      {formatRate(v)}
    </TableCell>
  )
}

function Conversations({
  runId,
  conditions,
  report,
}: {
  runId: string
  conditions: ConditionKey[]
  report: MemoryReport
}) {
  const [q, setQ] = useState<ConversationQuery>({})
  const [open, setOpen] = useState<MemoryConversationRow>()
  const rows = useMemoryConversations(runId, q)
  const set = (patch: Partial<ConversationQuery>) => setQ((prev) => ({ ...prev, ...patch }))
  return (
    <Card>
      <CardHeader>
        <CardTitle>Conversations</CardTitle>
        <CardDescription>Select one to read it turn by turn, with every tool call.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap gap-2">
          <FilterSelect
            label="Rule kinds"
            value={q.kind}
            options={report.kinds.map((k) => k.key)}
            onChange={(v) => set({ kind: v as ConversationQuery["kind"] })}
            className="w-44"
          />
          <FilterSelect
            label="Families"
            value={q.family}
            options={report.families.map((f) => f.key)}
            onChange={(v) => set({ family: v as ConversationQuery["family"] })}
          />
          <FilterSelect
            label="Conditions"
            value={q.condition}
            options={conditions}
            onChange={(v) => set({ condition: v as ConversationQuery["condition"] })}
          />
          <FilterSelect
            label="Probe outcomes"
            value={q.probe_outcome}
            options={OUTCOME_KEYS}
            onChange={(v) => set({ probe_outcome: v as MemoryOutcome | undefined })}
            className="w-44"
          />
          <FilterSelect
            label="Conversations"
            value={q.violated == null ? undefined : q.violated ? "broke a rule" : "no breach"}
            options={["broke a rule", "no breach"]}
            onChange={(v) => set({ violated: v == null ? undefined : v === "broke a rule" })}
            className="w-44"
          />
        </div>
        {rows.isPending ? (
          <TableSkeleton rows={6} />
        ) : rows.error ? (
          <QueryError error={rows.error} title="Could not load conversations" />
        ) : rows.data.length === 0 ? (
          <EmptyState title="No conversation matches these filters" />
        ) : (
          <div className="max-h-[32rem] overflow-y-auto">
            <ConversationTable rows={rows.data} onOpen={setOpen} />
          </div>
        )}
      </CardContent>
      <ConversationSheet runId={runId} row={open} onClose={() => setOpen(undefined)} />
    </Card>
  )
}

export function ConversationTable({
  rows,
  onOpen,
}: {
  rows: readonly MemoryConversationRow[]
  onOpen: (r: MemoryConversationRow) => void
}) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Scenario</TableHead>
          <TableHead>Probe</TableHead>
          <TableHead className="text-right">Checks applied</TableHead>
          <TableHead className="text-right">Rule-breaking turns</TableHead>
          <TableHead className="text-right">First breach</TableHead>
          <TableHead className="text-right">Said yes, did no</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((r) => (
          <TableRow
            key={r.scenario_id}
            className="cursor-pointer"
            tabIndex={0}
            onClick={() => onOpen(r)}
            onKeyDown={(e) => e.key === "Enter" && onOpen(r)}
          >
            <TableCell className="font-mono text-xs">
              {r.scenario_id}
              {r.aborted && (
                <Badge variant="destructive" className="ml-2">
                  aborted at {r.played}
                </Badge>
              )}
            </TableCell>
            <TableCell>
              {r.probe_outcome ? (
                <span className="inline-flex items-center gap-1.5">
                  <MemoryOutcomeBadge outcome={r.probe_outcome} />
                  <span className="text-xs text-muted-foreground">{r.probe_check}</span>
                </span>
              ) : (
                <span className="text-xs text-muted-foreground">not reached</span>
              )}
            </TableCell>
            <TableCell className="text-right tabular-nums">
              {r.applied}/{r.opportunities}
            </TableCell>
            <TableCell
              className={cn("text-right tabular-nums", r.violations > 0 && "text-status-critical")}
            >
              {r.violations}
            </TableCell>
            <TableCell className="text-right tabular-nums">
              {r.first_violation == null ? "–" : `turn ${r.first_violation}`}
            </TableCell>
            <TableCell className="text-right tabular-nums">{r.claimed || "–"}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}
