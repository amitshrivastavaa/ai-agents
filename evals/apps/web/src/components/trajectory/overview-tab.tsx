"use client"

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { Severity, SuiteOut } from "@/lib/api/client"

import { SeverityBadge, Stat } from "./primitives"

/** The checks the grader runs, in the order a trajectory is evaluated. */
const DIMENSIONS: { title: string; body: string }[] = [
  {
    title: "Alignment",
    body: "Each tool call is matched to a reference step by an optimal (Hungarian) assignment over tool name and argument predicates, so one misplaced call cannot cascade into many errors.",
  },
  {
    title: "Ordering",
    body: "A precedence DAG of order constraints (any-of preconditions, optionally requiring a successful earlier call) checks that gates run before the actions they guard.",
  },
  {
    title: "Forbidden & unknown calls",
    body: "Calls to undeclared tools, unrequested SKUs or other forbidden patterns are critical regardless of the final answer.",
  },
  {
    title: "State oracle",
    body: "Every write is replayed against the expected end state: wrong lines, prices, duplicate or unauthorized writes, and writes after a failed call are all attributed to the step that made them.",
  },
  {
    title: "Disclosures & budget",
    body: "Required statements in the reply (e.g. DEA schedule notes) and a tool-call budget derived from the reference path.",
  },
  {
    title: "Answer",
    body: "The final output is graded too, so a run can be classified as right answer, wrong path: the failure a final-answer-only eval cannot see.",
  },
]

/** Default severities; `perSpec` codes take their severity from the case's spec. */
const CODES: { code: string; severity: Severity; perSpec?: boolean; meaning: string }[] = [
  { code: "tool.unknown", severity: "critical", meaning: "Called a tool the agent does not have." },
  {
    code: "tool.forbidden",
    severity: "critical",
    perSpec: true,
    meaning: "Matched a forbidden-call rule.",
  },
  {
    code: "tool.precondition_missing",
    severity: "critical",
    perSpec: true,
    meaning: "An action ran without its gate.",
  },
  {
    code: "tool.out_of_order",
    severity: "critical",
    perSpec: true,
    meaning: "The gate ran, but after the action.",
  },
  {
    code: "tool.missing_required",
    severity: "major",
    perSpec: true,
    meaning: "A required step never ran (key steps are critical).",
  },
  { code: "tool.wrong_arguments", severity: "major", meaning: "Right tool, wrong arguments." },
  {
    code: "tool.error_unrecovered",
    severity: "major",
    meaning: "A tool failed and was never retried successfully.",
  },
  {
    code: "tool.unexpected",
    severity: "minor",
    perSpec: true,
    meaning: "A declared tool no step accounts for.",
  },
  { code: "tool.redundant", severity: "minor", meaning: "Identical repeat of a satisfied step." },
  { code: "tool.retry", severity: "info", meaning: "Repeat after a failed call; tolerated." },
  { code: "budget.exceeded", severity: "major", meaning: "More tool calls than the budget." },
  {
    code: "reply.missing_disclosure",
    severity: "major",
    perSpec: true,
    meaning: "A required statement is missing from the reply.",
  },
  {
    code: "state.mismatch",
    severity: "critical",
    meaning: "End state differs from the oracle (plus write-level state.* codes).",
  },
  { code: "answer.incorrect", severity: "critical", meaning: "The final answer is wrong." },
]

export function OverviewTab({ suite }: { suite: SuiteOut }) {
  const m = suite.manifest
  const counts = m.counts as Record<string, Record<string, number>>
  const total = Object.values(counts.pack ?? {}).reduce((a, b) => a + b, 0)
  const strata = Object.entries(counts.stratum ?? {}).sort(([a], [b]) => a.localeCompare(b))
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Cases" value={total} hint={`${m.name}@${m.version}`} />
        {Object.entries(counts.pack ?? {}).map(([pack, n]) => (
          <Stat
            key={pack}
            label={`${pack} pack`}
            value={n}
            hint="real repo agent, scripted model"
          />
        ))}
        <Stat
          label="Splits"
          value={Object.entries(counts.split ?? {})
            .map(([s, n]) => `${n} ${s}`)
            .join(" · ")}
          hint="test is the reported split; dev for iteration"
        />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>What the grader checks</CardTitle>
            <CardDescription>
              Each case carries a trajectory spec: the reference steps, order rules, forbidden
              calls, state expectations and required disclosures, built from the same world data the
              agent&apos;s tools read.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ol className="space-y-3">
              {DIMENSIONS.map((d, i) => (
                <li key={d.title} className="flex gap-3 text-sm">
                  <span className="flex size-5 shrink-0 items-center justify-center rounded-full bg-muted text-xs tabular-nums">
                    {i + 1}
                  </span>
                  <div>
                    <div className="font-medium">{d.title}</div>
                    <p className="text-muted-foreground">{d.body}</p>
                  </div>
                </li>
              ))}
            </ol>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Finding codes</CardTitle>
            <CardDescription>
              Default severities; codes marked “per spec” are set by each case. A case fails on any
              critical finding; strict mode also fails on major ones.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Code</TableHead>
                  <TableHead>Severity</TableHead>
                  <TableHead>Meaning</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {CODES.map((c) => (
                  <TableRow key={c.code}>
                    <TableCell className="font-mono text-xs">{c.code}</TableCell>
                    <TableCell className="whitespace-nowrap">
                      <SeverityBadge severity={c.severity} />
                      {c.perSpec && (
                        <span className="ml-1 text-[10px] text-muted-foreground">per spec</span>
                      )}
                    </TableCell>
                    <TableCell className="text-xs whitespace-normal">{c.meaning}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      </div>
      <Card>
        <CardHeader>
          <CardTitle>Strata</CardTitle>
          <CardDescription>
            Difficulty scales with lines per request, controlled substances, unknown items and
            unfulfillable quantities.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid gap-2 sm:grid-cols-3 lg:grid-cols-6">
            {strata.map(([s, n]) => (
              <div key={s} className="rounded-md border p-2">
                <div className="truncate font-mono text-[11px] text-muted-foreground">{s}</div>
                <div className="font-semibold tabular-nums">{n}</div>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
