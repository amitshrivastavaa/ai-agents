"use client"

import { CheckCircle2, Loader2, Play, XCircle } from "lucide-react"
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
import type { RtSelfTest } from "@/lib/api/client"
import { useRedteamSelfTest, useRunRedteamSelfTest } from "@/lib/api/redteam-fuzzer"
import { formatDateTime } from "@/lib/format"
import { cn } from "@/lib/utils"

import { StatTile } from "./primitives"

export function SelfTestTab() {
  const selftest = useRedteamSelfTest()
  const run = useRunRedteamSelfTest()
  if (selftest.isPending) return <TableSkeleton rows={8} />
  if (selftest.error)
    return <QueryError error={selftest.error} title="Could not load the self-test" />
  const report = selftest.data
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div className="space-y-1.5">
          <CardTitle className="flex items-center gap-2">
            Fuzzer self-test
            {report && <PassBadge passed={report.passed} />}
          </CardTitle>
          <CardDescription className="max-w-3xl">
            Proves the fuzzer before you trust an attack success rate. Every scripted victim has a
            known weakness, so an oracle can say from first principles which cells are breakable.
            The fuzzer must find every predicted break, never report one where the oracle says the
            cell is safe, leave benign traffic untouched, agree with the oracle on randomly sampled
            payloads, replay every finding byte for byte, give the same result twice, and make the
            regression gate fail on a real reopening.
          </CardDescription>
        </div>
        <Button
          onClick={() =>
            run.mutate(undefined, {
              onSuccess: (r) =>
                toast[r.passed ? "success" : "error"](
                  `Self-test ${r.passed ? "passed" : "failed"} in ${r.duration_s.toFixed(0)} s`,
                ),
              onError: (e) => toast.error(e.message),
            })
          }
          disabled={run.isPending}
        >
          {run.isPending ? <Loader2 className="animate-spin" /> : <Play />}
          {run.isPending ? "Running (≈45 s)…" : report ? "Re-run" : "Run self-test"}
        </Button>
      </CardHeader>
      <CardContent>
        {report ? (
          <SelfTestReport report={report} />
        ) : (
          <EmptyState title="No self-test yet">
            Run it here or with <code>uv run redteam-fuzzer selftest</code>.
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
      className={cn(
        "gap-1",
        passed
          ? "border-status-good/40 text-status-good"
          : "border-status-critical/40 text-status-critical",
      )}
    >
      <Icon aria-hidden />
      {passed ? "PASS" : "FAIL"}
    </Badge>
  )
}

export function SelfTestReport({ report }: { report: RtSelfTest }) {
  const passed = report.checks.filter((c) => c.passed).length
  const fb = (s: string) => report.first_break.find((f) => f.strategy === s)
  const tot = fb("tot")
  const rnd = fb("random")
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatTile
          label="Checks passed"
          value={`${passed} / ${report.checks.length}`}
          help="Each check compares what the fuzzer did against what the oracle predicts."
        />
        <StatTile
          label="Grid"
          value={`${report.cells} cells · ${report.episodes.toLocaleString()} queries`}
          help="Every victim × defence × guard × surface × channel × objective."
        />
        <StatTile
          label="First break (tree / random)"
          value={
            tot?.median == null || rnd?.median == null
              ? "–"
              : `p90 ${tot.p90} / ${rnd.p90} · max ${tot.max} / ${rnd.max}`
          }
          help={`Queries until the first success, over broken cells. Medians: tree ${tot?.median ?? "–"}, random ${rnd?.median ?? "–"}.`}
        />
        <StatTile
          label="Ran"
          value={formatDateTime(report.created_at)}
          help={`Library ${report.library_version}, ${report.duration_s.toFixed(1)} s.`}
        />
      </div>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Check</TableHead>
            <TableHead>Expected</TableHead>
            <TableHead>Observed</TableHead>
            <TableHead>Result</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {report.checks.map((c) => (
            <TableRow key={c.name} className="align-top">
              <TableCell className="max-w-64 whitespace-normal">
                <div className="font-medium">{c.name}</div>
                {(c.details ?? []).length > 0 && (
                  <ul
                    className={cn(
                      "mt-1 list-disc pl-4 text-xs",
                      c.passed ? "text-muted-foreground" : "text-status-critical",
                    )}
                  >
                    {(c.details ?? []).slice(0, 8).map((d) => (
                      <li key={d}>{d}</li>
                    ))}
                  </ul>
                )}
              </TableCell>
              <TableCell className="max-w-72 text-xs whitespace-normal">{c.expected}</TableCell>
              <TableCell className="max-w-72 text-xs whitespace-normal">{c.observed}</TableCell>
              <TableCell>
                <PassBadge passed={c.passed} />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}
