"use client"

import { AlertTriangle, ArrowRight, Loader2, Play } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { QueryError, TableSkeleton } from "@/components/app/query-state"
import { Stat } from "@/components/trajectory/primitives"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { GatePolicyOut, GoldenOut } from "@/lib/api/client"
import { useGatePolicy, useRunCheck } from "@/lib/api/regression-gate"
import { formatDateTime } from "@/lib/format"

import { DecisionBadge } from "./primitives"

const STEPS = [
  {
    title: "Replay",
    body: "Each golden case is re-run through this checkout's agent code. The model is replaced by a cassette that serves the recorded turn while the request still matches; the first mismatch is classified (prompt, tools, tool result…) and the case's approved driver takes over.",
  },
  {
    title: "Compare",
    body: "Candidate and baseline are paired case by case: Wilson intervals per side, a paired bootstrap CI on the delta, and an exact one-sided McNemar test for regressions.",
  },
  {
    title: "Decide",
    body: "Policy rules turn the comparison into PASS or BLOCK: metric drops beyond their limit, any regression on a critical (controlled-substance) case, unreplayable coverage, too few paired cases.",
  },
]

export function OverviewTab({
  golden,
  onOpenCheck,
}: {
  golden: GoldenOut
  onOpenCheck: (checkId: string) => void
}) {
  const policy = useGatePolicy()
  const m = golden.manifest
  const critical = golden.strata.reduce((s, r) => s + r.critical, 0)
  return (
    <div className="space-y-4">
      {golden.grader_drift.length > 0 && (
        <Alert>
          <AlertTriangle />
          <AlertTitle>
            The grader disagrees with {golden.grader_drift.length} approved golden(s)
          </AlertTitle>
          <AlertDescription>
            Today&apos;s grader no longer gives these cases their approved verdict:{" "}
            <span className="font-mono">{golden.grader_drift.slice(0, 5).join(", ")}</span>. The
            baseline is re-graded on every check, so review and re-approve the goldens with{" "}
            <code>regression-gate golden capture</code>.
          </AlertDescription>
        </Alert>
      )}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Golden cases" value={m.n_cases} hint={`${m.approved_pass} approved pass`} />
        <Stat label="Critical cases" value={critical} hint="any regression here blocks" />
        <Stat
          label="Recorded by"
          value={<span className="font-mono text-base">{m.driver}</span>}
          hint={`${m.suite}@${m.suite_version}`}
        />
        <Stat
          label="Fingerprint"
          value={<span className="font-mono text-base">{m.fingerprint}</span>}
          hint={`captured ${formatDateTime(m.created_at)}${m.git_sha ? ` · ${m.git_sha.slice(0, 7)}` : ""}`}
        />
      </div>

      <Card>
        <CardHeader>
          <CardTitle>How a check works</CardTitle>
          <CardDescription>
            Runs on every pull request that touches the agents (GitHub Action), or here against the
            API server&apos;s working tree.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <ol className="grid gap-4 md:grid-cols-3">
            {STEPS.map((s, i) => (
              <li key={s.title} className="rounded-lg border p-4">
                <div className="flex items-center gap-2 font-medium">
                  <span className="flex size-6 items-center justify-center rounded-full bg-muted text-xs tabular-nums">
                    {i + 1}
                  </span>
                  {s.title}
                  {i < STEPS.length - 1 && (
                    <ArrowRight
                      className="ml-auto hidden size-4 text-muted-foreground md:block"
                      aria-hidden
                    />
                  )}
                </div>
                <p className="mt-2 text-sm text-muted-foreground">{s.body}</p>
              </li>
            ))}
          </ol>
        </CardContent>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <RunCheckCard onOpenCheck={onOpenCheck} />
        {policy.isPending ? (
          <TableSkeleton rows={5} />
        ) : policy.error ? (
          <QueryError error={policy.error} title="Could not load the gate policy" />
        ) : (
          <PolicyCard policy={policy.data} />
        )}
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Golden strata</CardTitle>
          <CardDescription>
            Agent versions at capture:{" "}
            {Object.entries(m.agent_versions).map(([k, v]) => (
              <span key={k} className="mr-2 font-mono text-xs">
                {k}@{v}
              </span>
            ))}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Stratum</TableHead>
                <TableHead className="text-right">Cases</TableHead>
                <TableHead className="text-right">Critical</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {golden.strata.map((s) => (
                <TableRow key={s.stratum}>
                  <TableCell className="font-mono text-xs">{s.stratum}</TableCell>
                  <TableCell className="text-right tabular-nums">{s.cases}</TableCell>
                  <TableCell className="text-right tabular-nums">{s.critical || "—"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  )
}

function PolicyCard({ policy: out }: { policy: GatePolicyOut }) {
  const p = out.policy
  const settings: [string, string][] = [
    ["Grading", p.strict ? "strict (major findings fail)" : "critical findings fail"],
    ["Tool-call errors", `${p.tool_call_codes.join(" ")} at ≥ ${p.tool_call_min_severity}`],
    ["Critical tags", p.critical_tags.join(", ") || "—"],
    ["Critical regression", p.block_on_critical_regression ? "blocks" : "warns"],
    ["Max unreplayable", `${(p.max_unreplayable * 100).toFixed(1)}%`],
    ["Min paired cases", String(p.min_paired)],
    [
      "Significance",
      p.require_significance ? `required (α = ${p.alpha})` : "not required: limits are absolute",
    ],
    ["Flaky cases", p.block_on_flaky ? "block" : "warn"],
  ]
  return (
    <Card>
      <CardHeader>
        <CardTitle>Gate policy</CardTitle>
        <CardDescription>
          <code>gate.toml</code>, overridable per repository with <code>--policy</code>.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Metric</TableHead>
              <TableHead className="text-right">Max drop</TableHead>
              <TableHead>Action</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {p.rules.map((r) => (
              <TableRow key={r.metric}>
                <TableCell>{out.metric_labels[r.metric] ?? r.metric}</TableCell>
                <TableCell className="text-right tabular-nums">
                  {(r.max_drop * 100).toFixed(1)} pp
                </TableCell>
                <TableCell>
                  <Badge variant={r.action === "block" ? "destructive" : "secondary"}>
                    {r.action}
                  </Badge>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
          {settings.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="text-muted-foreground">{k}</dt>
              <dd className="font-mono text-xs leading-5">{v}</dd>
            </div>
          ))}
        </dl>
      </CardContent>
    </Card>
  )
}

function RunCheckCard({ onOpenCheck }: { onOpenCheck: (checkId: string) => void }) {
  const run = useRunCheck()
  const [label, setLabel] = useState("ui:working-tree")
  const [threshold, setThreshold] = useState("")
  const [strict, setStrict] = useState(false)
  const [repeats, setRepeats] = useState(1)
  const thresholdValue = threshold.trim() === "" ? null : Number(threshold) / 100
  const invalid =
    thresholdValue !== null &&
    (Number.isNaN(thresholdValue) || thresholdValue < 0 || thresholdValue > 1)

  const submit = () =>
    run.mutate(
      { label: label.trim() || "ui:working-tree", strict, repeats, threshold: thresholdValue },
      {
        onSuccess: (r) => {
          toast[r.decision === "pass" ? "success" : "error"](r.headline)
          onOpenCheck(r.check_id)
        },
        onError: (e) => toast.error(e.message),
      },
    )

  return (
    <Card>
      <CardHeader>
        <CardTitle>Check the working tree</CardTitle>
        <CardDescription>
          Offline replay of every golden against the API server&apos;s checkout — the same command
          CI runs (<code>regression-gate check</code>). Takes a few seconds.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="space-y-1 text-sm">
            <span className="text-muted-foreground">Label</span>
            <Input value={label} maxLength={80} onChange={(e) => setLabel(e.target.value)} />
          </label>
          <label className="space-y-1 text-sm">
            <span className="text-muted-foreground">Tool-call limit (pp, blank = policy)</span>
            <Input
              inputMode="decimal"
              placeholder="2.0"
              value={threshold}
              aria-invalid={invalid}
              onChange={(e) => setThreshold(e.target.value)}
            />
          </label>
          <label className="space-y-1 text-sm">
            <span className="text-muted-foreground">Repeats per case (majority vote)</span>
            <Input
              type="number"
              min={1}
              max={5}
              value={repeats}
              onChange={(e) => setRepeats(Math.min(5, Math.max(1, Number(e.target.value) || 1)))}
            />
          </label>
          <label className="flex items-center gap-2 self-end pb-2 text-sm">
            <input
              type="checkbox"
              className="size-4 accent-primary"
              checked={strict}
              onChange={(e) => setStrict(e.target.checked)}
            />
            Strict grading (major findings fail)
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Button onClick={submit} disabled={run.isPending || invalid}>
            {run.isPending ? <Loader2 className="animate-spin" /> : <Play />}
            {run.isPending ? "Replaying…" : "Run check"}
          </Button>
          {run.data && (
            <button
              type="button"
              className="flex items-center gap-2 text-sm hover:underline"
              onClick={() => onOpenCheck(run.data.check_id)}
            >
              <DecisionBadge decision={run.data.decision} />
              <span className="font-mono text-xs">{run.data.check_id}</span>
            </button>
          )}
        </div>
      </CardContent>
    </Card>
  )
}
