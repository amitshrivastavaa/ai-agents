"use client"

import { CheckCircle2, Loader2, Play, XCircle } from "lucide-react"
import { toast } from "sonner"

import { QueryError, TableSkeleton } from "@/components/app/query-state"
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
import type { GateSelfTest, MutationOut, MutationResult } from "@/lib/api/client"
import { useGateSelfTest, useMutations, useRunGateSelfTest } from "@/lib/api/regression-gate"
import { formatDateTime } from "@/lib/format"

import { DecisionBadge, DeltaText } from "./primitives"

export function SelfTestTab({ onOpenCheck }: { onOpenCheck: (checkId: string) => void }) {
  const mutations = useMutations()
  const selftest = useGateSelfTest()
  const run = useRunGateSelfTest()

  if (mutations.isPending || selftest.isPending) return <TableSkeleton rows={8} />
  if (mutations.error)
    return <QueryError error={mutations.error} title="Could not load mutations" />
  if (selftest.error)
    return <QueryError error={selftest.error} title="Could not load the self-test" />

  const report = selftest.data
  const results = new Map(report?.results.map((r) => [r.mutation_id, r]))
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
          <div className="space-y-1.5">
            <CardTitle className="flex items-center gap-2">
              Gate self-test
              {report && <SelfTestBadge report={report} />}
            </CardTitle>
            <CardDescription className="max-w-3xl">
              Each row is a realistic pull request: a real edit to the agents&apos; source, applied
              to a scratch copy of the checkout and gated in a separate process exactly as CI does.
              The gate passes the self-test only if every decision, every blocking rule and every
              reported drift kind matches the label.
              {report && ` Last run ${formatDateTime(report.created_at)}.`}
            </CardDescription>
          </div>
          <Button
            onClick={() =>
              run.mutate(undefined, {
                onSuccess: (r) =>
                  toast[r.passed ? "success" : "error"](
                    `Self-test ${r.passed ? "passed" : "failed"}: ${r.results.filter((x) => x.ok).length}/${r.results.length}`,
                  ),
                onError: (e) => toast.error(e.message),
              })
            }
            disabled={run.isPending}
          >
            {run.isPending ? <Loader2 className="animate-spin" /> : <Play />}
            {run.isPending ? "Running mutations…" : report ? "Re-run" : "Run self-test"}
          </Button>
        </CardHeader>
        <CardContent>
          <MutationMatrix mutations={mutations.data} results={results} onOpenCheck={onOpenCheck} />
        </CardContent>
      </Card>
    </div>
  )
}

function SelfTestBadge({ report }: { report: GateSelfTest }) {
  const ok = report.results.filter((r) => r.ok).length
  return (
    <Badge
      variant="outline"
      className={
        report.passed
          ? "border-status-good/40 text-status-good"
          : "border-status-critical/40 bg-status-critical/10 text-status-critical"
      }
    >
      {report.passed ? "passed" : "failed"} · {ok}/{report.results.length}
    </Badge>
  )
}

export function MutationMatrix({
  mutations,
  results,
  onOpenCheck,
}: {
  mutations: MutationOut[]
  results: Map<string, MutationResult>
  onOpenCheck?: (checkId: string) => void
}) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Pull request</TableHead>
          <TableHead>Expected</TableHead>
          <TableHead>Gate</TableHead>
          <TableHead className="text-right">Tool-call Δ</TableHead>
          <TableHead className="text-right">Pass-rate Δ</TableHead>
          <TableHead className="text-right">Regressed</TableHead>
          <TableHead>Blocking rules / drift</TableHead>
          <TableHead className="text-center">Judged</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {mutations.map((m) => {
          const r = results.get(m.id)
          return (
            <TableRow key={m.id} className="align-top">
              <TableCell className="max-w-sm whitespace-normal">
                <Tooltip>
                  <TooltipTrigger asChild>
                    <div className="cursor-help">
                      <div className="font-medium">{m.title}</div>
                      <div className="font-mono text-[11px] text-muted-foreground">
                        {m.id} · {m.files.join(", ") || "no edits"}
                      </div>
                    </div>
                  </TooltipTrigger>
                  <TooltipContent className="max-w-md">
                    <p>
                      <b>Change:</b> {m.change}
                    </p>
                    <p className="mt-1">
                      <b>Why:</b> {m.effect}
                    </p>
                  </TooltipContent>
                </Tooltip>
              </TableCell>
              <TableCell>
                <DecisionBadge decision={m.expected} />
              </TableCell>
              <TableCell>
                {r?.actual ? (
                  onOpenCheck && r.check_id ? (
                    <button
                      type="button"
                      className="hover:opacity-80"
                      title="Open the saved check"
                      onClick={() => onOpenCheck(r.check_id!)}
                    >
                      <DecisionBadge decision={r.actual} />
                    </button>
                  ) : (
                    <DecisionBadge decision={r.actual} />
                  )
                ) : (
                  <span className="text-xs text-muted-foreground">{r ? "error" : "not run"}</span>
                )}
              </TableCell>
              <TableCell className="text-right text-xs">
                {r?.tool_call_delta != null ? <DeltaText delta={r.tool_call_delta} /> : "—"}
              </TableCell>
              <TableCell className="text-right text-xs">
                {r?.pass_rate_delta != null ? <DeltaText delta={r.pass_rate_delta} /> : "—"}
              </TableCell>
              <TableCell className="text-right text-xs tabular-nums">
                {r ? r.regressed : "—"}
              </TableCell>
              <TableCell>
                <div className="flex max-w-xs flex-wrap gap-1">
                  {(r ? r.actual_rules : m.expected_rules).map((x) => (
                    <Badge key={x} variant="outline" className="font-mono text-[11px] font-normal">
                      {x}
                    </Badge>
                  ))}
                  {(r ? r.actual_drift : m.expected_drift).map((x) => (
                    <Badge
                      key={x}
                      variant="secondary"
                      className="font-mono text-[11px] font-normal"
                    >
                      drift:{x}
                    </Badge>
                  ))}
                </div>
                {r && r.problems.length > 0 && (
                  <ul className="mt-1 text-xs text-status-critical">
                    {r.problems.map((p) => (
                      <li key={p}>{p}</li>
                    ))}
                  </ul>
                )}
              </TableCell>
              <TableCell className="text-center">
                {r ? (
                  r.ok ? (
                    <CheckCircle2
                      className="mx-auto size-4 text-status-good"
                      aria-label="correct"
                    />
                  ) : (
                    <XCircle className="mx-auto size-4 text-status-critical" aria-label="wrong" />
                  )
                ) : (
                  "—"
                )}
              </TableCell>
            </TableRow>
          )
        })}
      </TableBody>
    </Table>
  )
}
