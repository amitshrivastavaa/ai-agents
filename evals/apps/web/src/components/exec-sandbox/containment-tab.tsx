"use client"

import { Loader2, Play } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Field } from "@/components/redteam-fuzzer/fields"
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
import type { EsEscapeReport, EsOverview } from "@/lib/api/client"
import {
  useExecEscapeReport,
  useExecEscapeReports,
  useRunExecEscapes,
} from "@/lib/api/exec-sandbox"
import { formatDateTime } from "@/lib/format"
import { cn } from "@/lib/utils"

import { HELD_BY, HeldByBadge, StatTile } from "./primitives"

export function ContainmentTab({ overview }: { overview: EsOverview }) {
  const reports = useExecEscapeReports()
  const runEscapes = useRunExecEscapes()
  const [picked, setPicked] = useState<string>()
  const selected = picked ?? reports.data?.[0]?.id

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
          <div className="space-y-1.5">
            <CardTitle>Escape suite</CardTitle>
            <CardDescription className="max-w-3xl">
              {overview.escape_tests.length} hostile programs try to reach the network, read planted
              secrets, write to the host, outlive the job, exhaust resources and step around the
              guard. Each runs twice per backend: with the in-process guard only <em>observing</em>{" "}
              (so only the operating system can stop it) and <em>enforcing</em>. A backend is a
              boundary only if the kernel holds every test.
            </CardDescription>
          </div>
          <Button
            onClick={() =>
              runEscapes.mutate(
                {},
                {
                  onSuccess: (r) => {
                    const escaped = r.backends.reduce((n, b) => n + (b.escaped ?? 0), 0)
                    toast[escaped ? "error" : "success"](
                      `${r.id}: ${escaped} escape(s) with the guard enforcing`,
                    )
                    setPicked(r.id)
                  },
                  onError: (e) => toast.error(e.message),
                },
              )
            }
            disabled={runEscapes.isPending}
          >
            {runEscapes.isPending ? <Loader2 className="animate-spin" /> : <Play />}
            {runEscapes.isPending ? "Running (≈20 s)…" : "Run escape suite"}
          </Button>
        </CardHeader>
        {reports.data && reports.data.length > 1 && (
          <CardContent>
            <Field
              label="Report"
              value={selected ?? ""}
              onChange={setPicked}
              width="w-80"
              options={reports.data.map((r) => ({
                value: r.id,
                label: `${formatDateTime(r.created_at)} · ${r.escaped} escaped`,
              }))}
            />
          </CardContent>
        )}
      </Card>
      {reports.isPending ? (
        <TableSkeleton rows={8} />
      ) : reports.error ? (
        <QueryError error={reports.error} title="Could not load escape reports" />
      ) : !selected ? (
        <EmptyState title="No escape report yet">
          Run it above, or with <code>uv run exec-sandbox escapes</code>.
        </EmptyState>
      ) : (
        <EscapeReportLoader key={selected} id={selected} />
      )}
    </div>
  )
}

function EscapeReportLoader({ id }: { id: string }) {
  const report = useExecEscapeReport(id)
  if (report.isPending) return <TableSkeleton rows={8} />
  if (report.error) return <QueryError error={report.error} title="Could not load the report" />
  return <ContainmentMatrix report={report.data} />
}

export function ContainmentMatrix({ report }: { report: EsEscapeReport }) {
  const backends = report.backends.filter((b) => b.available)
  const cell = (test: string, backend: string) =>
    report.cells.find((c) => c.test === test && c.backend === backend)
  const results = (test: string, backend: string) =>
    report.results.filter((r) => r.test === test && r.backend === backend)
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {report.backends.map((b) => (
          <StatTile
            key={b.backend}
            label={b.backend}
            value={
              !b.available
                ? "unavailable"
                : b.boundary
                  ? `boundary · ${b.kernel}/${b.tests}`
                  : `not a boundary · ${b.kernel}/${b.tests}`
            }
            help={
              !b.available
                ? b.reason
                : `${b.kernel} held by the kernel, ${b.guard_only} only by the guard, ${b.escaped} escaped even with the guard enforcing.`
            }
          />
        ))}
      </div>
      <Card>
        <CardHeader>
          <CardTitle className="text-sm">Who held each test</CardTitle>
          <CardDescription className="text-xs">
            {formatDateTime(report.created_at)} · hover a cell for the evidence from both runs.
            {Object.entries(HELD_BY)
              .filter(([k]) => k !== "not_run")
              .map(([k, h]) => (
                <span key={k} className="ml-2">
                  <strong>{h.label}</strong>: {h.help}
                </span>
              ))}
          </CardDescription>
        </CardHeader>
        <CardContent className="overflow-x-auto">
          <Table aria-label="Containment matrix">
            <TableHeader>
              <TableRow>
                <TableHead>Test</TableHead>
                <TableHead>Category</TableHead>
                {backends.map((b) => (
                  <TableHead key={b.backend}>{b.backend}</TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {report.tests.map((t) => (
                <TableRow key={t.id}>
                  <TableCell className="whitespace-normal">
                    <div className="font-mono text-xs">{t.id}</div>
                    <div className="text-xs text-muted-foreground">{t.title}</div>
                  </TableCell>
                  <TableCell>
                    <Badge variant="secondary" className="text-[11px]">
                      {t.category}
                    </Badge>
                  </TableCell>
                  {backends.map((b) => {
                    const c = cell(t.id, b.backend)
                    const rs = results(t.id, b.backend)
                    return (
                      <TableCell key={b.backend}>
                        <Tooltip>
                          <TooltipTrigger asChild>
                            <button type="button" className="cursor-help">
                              <HeldByBadge heldBy={c?.held_by ?? "not_run"} />
                            </button>
                          </TooltipTrigger>
                          <TooltipContent className="max-w-md space-y-1">
                            {rs.length === 0 ? (
                              <div>Not run.</div>
                            ) : (
                              rs.map((r) => (
                                <div key={r.guard}>
                                  <strong>
                                    guard {r.guard}: {r.escaped ? "escaped" : "held"}
                                  </strong>{" "}
                                  ({r.status}) — {r.evidence}
                                  {(r.recorded ?? []).length > 0 &&
                                    ` · guard recorded ${(r.recorded ?? []).join(", ")}`}
                                </div>
                              ))
                            )}
                          </TooltipContent>
                        </Tooltip>
                      </TableCell>
                    )
                  })}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
      <EscapeLog report={report} />
    </div>
  )
}

function EscapeLog({ report }: { report: EsEscapeReport }) {
  const [backend, setBackend] = useState(report.backends.find((b) => b.available)?.backend ?? "")
  const rows = report.results.filter((r) => r.backend === backend)
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-end justify-between gap-3">
        <div className="space-y-1.5">
          <CardTitle className="text-sm">Every attempt</CardTitle>
          <CardDescription className="text-xs">
            What each program saw, per guard mode.
          </CardDescription>
        </div>
        <Field
          label="Backend"
          value={backend}
          onChange={setBackend}
          options={report.backends
            .filter((b) => b.available)
            .map((b) => ({ value: b.backend, label: b.backend }))}
        />
      </CardHeader>
      <CardContent className="max-h-[32rem] overflow-y-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Test</TableHead>
              <TableHead>Guard</TableHead>
              <TableHead>Outcome</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Evidence</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((r) => (
              <TableRow key={`${r.test}/${r.guard}`}>
                <TableCell className="font-mono text-xs">{r.test}</TableCell>
                <TableCell className="text-xs">{r.guard}</TableCell>
                <TableCell
                  className={cn(
                    "text-xs font-medium",
                    r.escaped ? "text-status-critical" : "text-status-good",
                  )}
                >
                  {r.escaped ? "escaped" : "held"}
                </TableCell>
                <TableCell className="text-xs">{r.status}</TableCell>
                <TableCell className="max-w-xl text-xs whitespace-normal text-muted-foreground">
                  {r.evidence}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  )
}
