"use client"

import { CheckCircle2, Loader2, Play, XCircle } from "lucide-react"
import { useMemo } from "react"
import { toast } from "sonner"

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
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { ChaosCell, ChaosOutcomeClass, ChaosSelfTest } from "@/lib/api/client"
import { useChaosSelfTest, useRunChaosSelfTest } from "@/lib/api/chaos-harness"

import { formatSeconds, OutcomeBadge, StatTile } from "./primitives"

export function SelfTestTab() {
  const selftest = useChaosSelfTest()
  const run = useRunChaosSelfTest()
  if (selftest.isPending) return <TableSkeleton rows={8} />
  if (selftest.error)
    return <QueryError error={selftest.error} title="Could not load the self-test" />
  const report = selftest.data
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div className="space-y-1.5">
          <CardTitle className="flex items-center gap-2">
            Harness self-test
            {report && <PassBadge passed={report.passed} />}
          </CardTitle>
          <CardDescription className="max-w-3xl">
            Proves the probes and the grader before you trust a run. Every client with a known
            defect is run against every fault profile; its labelled defects must be found where they
            can show (recall) and nothing else may fire on the client layer (precision). The grading
            cells pin known agent behaviours to their outcome classes. The whole matrix is run twice
            to check it is deterministic.
          </CardDescription>
        </div>
        <Button
          onClick={() =>
            run.mutate(undefined, {
              onSuccess: (r) =>
                toast[r.passed ? "success" : "error"](
                  `Self-test ${r.passed ? "passed" : "failed"} in ${formatSeconds(r.duration_s)}`,
                ),
              onError: (e) => toast.error(e.message),
            })
          }
          disabled={run.isPending}
        >
          {run.isPending ? <Loader2 className="animate-spin" /> : <Play />}
          {run.isPending ? "Running matrix (≈1–2 min)…" : report ? "Re-run" : "Run self-test"}
        </Button>
      </CardHeader>
      <CardContent>
        {report ? (
          <SelfTestReport report={report} />
        ) : (
          <EmptyState title="No self-test yet">
            Run it here or with <code>uv run chaos-harness selftest</code>.
          </EmptyState>
        )}
      </CardContent>
    </Card>
  )
}

function PassBadge({ passed }: { passed: boolean }) {
  const Icon = passed ? CheckCircle2 : XCircle
  return (
    <Badge
      variant="outline"
      className={
        passed
          ? "border-status-good/40 text-status-good"
          : "border-status-critical/40 bg-status-critical/10 text-status-critical"
      }
    >
      <Icon aria-hidden />
      {passed ? "passed" : "failed"}
    </Badge>
  )
}

export function SelfTestReport({ report }: { report: ChaosSelfTest }) {
  const cells = report.cells
  const clientCells = cells.filter((c) => c.kind === "client")
  const gradingCells = cells.filter((c) => c.kind !== "client")
  const sample = Object.entries(report.sample)
    .map(([k, v]) => `${v} ${k}`)
    .join(" + ")
  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <StatTile
          label="Matrix"
          value={`${report.clients} × ${report.profiles}`}
          help="Clients × fault profiles run, each on the sampled cases."
        />
        <StatTile label="Sample" value={sample || "–"} help="Cases sampled per pack, stratified." />
        <StatTile
          label="Recall failures"
          value={String(report.recall_failures)}
          help="Cells where a labelled defect that should show under this profile was not detected."
        />
        <StatTile
          label="Precision failures"
          value={String(report.precision_failures)}
          help="Cells where a client-layer probe fired that is not among the client's labelled defects."
        />
        <StatTile
          label="Grading failures"
          value={String(report.grading_failures)}
          help="Grading cells whose outcome classes differ from the expectation."
        />
        <StatTile
          label="Deterministic"
          value={report.deterministic ? "yes" : "no"}
          help={`A second pass produced identical results. Took ${formatSeconds(report.duration_s)}.`}
        />
      </div>
      <DetectionMatrix cells={clientCells} />
      <GradingTable cells={gradingCells} />
    </div>
  )
}

/** Clients down, profiles across; each cell shows what was found and whether it matched. */
export function DetectionMatrix({ cells }: { cells: readonly ChaosCell[] }) {
  const { clients, profiles, byKey } = useMemo(() => {
    const clients = [...new Set(cells.map((c) => c.client))]
    const profiles = [...new Set(cells.map((c) => c.profile))]
    const byKey = new Map(cells.map((c) => [`${c.client}|${c.profile}`, c]))
    return { clients, profiles, byKey }
  }, [cells])
  if (cells.length === 0) return null
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-medium">Defect detection by client and profile</h3>
      <div className="overflow-x-auto">
        <Table className="text-xs">
          <TableHeader>
            <TableRow>
              <TableHead>Client</TableHead>
              {profiles.map((p) => (
                <TableHead key={p} className="text-center font-mono">
                  {p}
                </TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {clients.map((client) => (
              <TableRow key={client}>
                <TableCell className="font-mono">{client}</TableCell>
                {profiles.map((p) => {
                  const cell = byKey.get(`${client}|${p}`)
                  return (
                    <TableCell key={p} className="text-center">
                      {cell ? <MatrixCell cell={cell} /> : "–"}
                    </TableCell>
                  )
                })}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <p className="text-xs text-muted-foreground">
        A number is how many probe codes fired; ✓/✗ says whether the cell matched its labels. Hover
        for the codes, anything missing and anything unexpected.
      </p>
    </section>
  )
}

function MatrixCell({ cell }: { cell: ChaosCell }) {
  const missing = cell.missing ?? []
  const unexpected = cell.unexpected ?? []
  const Icon = cell.passed ? CheckCircle2 : XCircle
  return (
    <Tooltip>
      <TooltipTrigger
        className={
          "inline-flex items-center gap-1 rounded px-1.5 py-0.5 tabular-nums " +
          (cell.passed ? "text-muted-foreground" : "bg-status-critical/10 text-status-critical")
        }
        aria-label={`${cell.client} under ${cell.profile}: ${cell.passed ? "matched" : "mismatch"}`}
      >
        <Icon className="size-3.5" aria-hidden />
        {cell.detected.length}
      </TooltipTrigger>
      <TooltipContent className="max-w-sm space-y-1 font-mono text-[11px]">
        <div>detected: {cell.detected.join(", ") || "none"}</div>
        {missing.length > 0 && <div>missing: {missing.join(", ")}</div>}
        {unexpected.length > 0 && <div>unexpected: {unexpected.join(", ")}</div>}
      </TooltipContent>
    </Tooltip>
  )
}

function GradingTable({ cells }: { cells: readonly ChaosCell[] }) {
  if (cells.length === 0) return null
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-medium">Grading cells</h3>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Cell</TableHead>
            <TableHead>Setup</TableHead>
            <TableHead>Outcomes</TableHead>
            <TableHead>Probe codes</TableHead>
            <TableHead className="text-center">Matched</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {cells.map((c) => (
            <TableRow key={c.id}>
              <TableCell className="max-w-72 whitespace-normal">{c.title}</TableCell>
              <TableCell className="font-mono text-[11px] text-muted-foreground">
                {c.client} · {c.brain} · {c.profile} · boundary {c.boundary ? "on" : "off"}
              </TableCell>
              <TableCell>
                <div className="flex flex-wrap gap-1">
                  {Object.entries(c.outcomes).map(([o, n]) => (
                    <span key={o} className="inline-flex items-center gap-1 text-xs tabular-nums">
                      <OutcomeBadge outcome={o as ChaosOutcomeClass} />
                      {n}
                    </span>
                  ))}
                </div>
              </TableCell>
              <TableCell className="font-mono text-[11px]">{c.detected.join(" ")}</TableCell>
              <TableCell className="text-center">
                <PassBadge passed={c.passed} />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </section>
  )
}
