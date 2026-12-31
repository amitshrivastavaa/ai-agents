"use client"

import { Loader2, Play } from "lucide-react"
import { toast } from "sonner"

import { EmptyState } from "@/components/app/query-state"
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
import type { FtSelftest } from "@/lib/api/client"
import { useRunFtSelftest } from "@/lib/api/framework-teardown"
import { formatDateTime } from "@/lib/format"

import { DecisionBadge, fmtP, fmtRate, isDecision, PassBadge } from "./primitives"

const FLAW_LABEL: Record<string, string> = {
  trim: "summarizes only the recent tail",
  leak: "shows the secret to the model on retry",
  retry_side_effects: "retries a tool that already charged",
  swallow_outage: "answers normally when every model is down",
  no_journal: "re-runs completed tools after a crash",
}

export function SelfTestTab({ report }: { report: FtSelftest | null | undefined }) {
  const run = useRunFtSelftest()
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div className="space-y-1.5">
          <CardTitle className="flex items-center gap-2">
            Planted-flaw self-test {report && <PassBadge passed={report.passed} />}
          </CardTitle>
          <CardDescription className="max-w-3xl">
            Before trusting a verdict about the framework, the whole pipeline (probes, scoring,
            statistics) is run against two copies of the reference loop: one with a known flaw
            planted for each hypothesis, one clean. Each test must flag the flawed copy and clear
            the clean one. No framework is involved, so this runs anywhere in seconds.
          </CardDescription>
        </div>
        <Button
          onClick={() =>
            run.mutate(undefined, {
              onSuccess: (r) =>
                toast[r.passed ? "success" : "error"](
                  `Self-test ${r.passed ? "passed" : "failed"}`,
                ),
              onError: (e) => toast.error(e.message),
            })
          }
          disabled={run.isPending}
        >
          {run.isPending ? <Loader2 className="animate-spin" /> : <Play />}
          {run.isPending ? "Running (≈15 s)…" : report ? "Re-run" : "Run self-test"}
        </Button>
      </CardHeader>
      <CardContent>
        {report ? (
          <div className="space-y-2">
            <p className="text-sm text-muted-foreground">
              {(report.checks ?? []).filter((c) => c.passed).length}/{(report.checks ?? []).length}{" "}
              checks passed · scale {report.scale} · {formatDateTime(report.created_at)}
            </p>
            <div className="w-0 min-w-full overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Hypothesis</TableHead>
                    <TableHead>Loop under test</TableHead>
                    <TableHead className="text-right">Rate</TableHead>
                    <TableHead className="text-right">p</TableHead>
                    <TableHead>Decision</TableHead>
                    <TableHead>Expected</TableHead>
                    <TableHead />
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(report.checks ?? []).map((c) => (
                    <TableRow key={`${c.hypothesis}-${c.variant}`}>
                      <TableCell className="font-medium">{c.hypothesis}</TableCell>
                      <TableCell className="text-sm whitespace-normal">
                        {c.variant === "flawed"
                          ? `Flawed: ${FLAW_LABEL[c.flaw ?? ""] ?? c.flaw}`
                          : "Clean reference loop"}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {fmtRate(c.verdict.treatment)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {fmtP(c.verdict.p_value)}
                      </TableCell>
                      <TableCell>
                        {isDecision(c.decision) ? (
                          <DecisionBadge decision={c.decision} />
                        ) : (
                          <span className="text-sm">{c.decision}</span>
                        )}
                      </TableCell>
                      <TableCell className="text-sm text-muted-foreground">{c.expected}</TableCell>
                      <TableCell>
                        <PassBadge passed={c.passed} />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </div>
        ) : (
          <EmptyState title="No self-test yet">
            Run it here or with <code>uv run framework-teardown selftest --save</code>.
          </EmptyState>
        )}
      </CardContent>
    </Card>
  )
}
