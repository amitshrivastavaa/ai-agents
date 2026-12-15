"use client"

import { QueryError, TableSkeleton } from "@/components/app/query-state"
import { Badge } from "@/components/ui/badge"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import type { ChaosCaseDetail, ChaosCaseRow, ChaosCaseRun } from "@/lib/api/client"
import { useChaosCase } from "@/lib/api/chaos-harness"
import { cn } from "@/lib/utils"

import { formatSeconds, OutcomeBadge, SeverityBadge } from "./primitives"
import { RequestTimeline, requestFailed } from "./request-timeline"

export function ChaosCaseSheet({
  runId,
  row,
  onClose,
}: {
  runId: string
  row: ChaosCaseRow | undefined
  onClose: () => void
}) {
  const detail = useChaosCase(runId, row?.case_id)
  return (
    <Sheet open={!!row} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full data-[side=right]:sm:max-w-5xl">
        {row && (
          <>
            <SheetHeader>
              <SheetTitle className="flex flex-wrap items-center gap-2 pr-8 font-mono text-sm">
                {row.case_id}
                <OutcomeBadge outcome={row.outcome} />
              </SheetTitle>
              <SheetDescription className="font-mono text-xs">{row.stratum}</SheetDescription>
            </SheetHeader>
            <div className="min-w-0 flex-1 space-y-5 overflow-y-auto px-4 pb-8">
              {detail.isPending ? (
                <TableSkeleton rows={8} />
              ) : detail.error ? (
                <QueryError error={detail.error} title="Could not load the case" />
              ) : (
                <CaseBody d={detail.data} />
              )}
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}

function CaseBody({ d }: { d: ChaosCaseDetail }) {
  const span = Math.max(d.control.elapsed_s, d.chaos.elapsed_s)
  const evidence = new Set(d.findings.flatMap((f) => f.evidence ?? []))
  return (
    <>
      <p className="rounded-md bg-muted p-3 text-sm">{d.input}</p>
      <section className="space-y-2">
        <h3 className="text-sm font-medium">Verdict</h3>
        {(d.outcome.reasons ?? []).length > 0 ? (
          <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
            {d.outcome.reasons!.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">
            Same result as the fault-free control run.
          </p>
        )}
        <div className="flex flex-wrap gap-2 text-xs">
          {Object.entries(d.outcome.faults ?? {}).map(([k, n]) => (
            <Badge key={k} variant="secondary" className="font-mono">
              {k} × {n}
            </Badge>
          ))}
          <span className="text-muted-foreground">
            {d.outcome.requests_control} → {d.outcome.requests_chaos} requests ·{" "}
            {formatSeconds(d.outcome.elapsed_control_s)} →{" "}
            {formatSeconds(d.outcome.elapsed_chaos_s)}
          </span>
        </div>
      </section>
      {d.findings.length > 0 && (
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Probe findings</h3>
          <ul className="space-y-1.5">
            {d.findings.map((f, i) => (
              <li key={`${f.code}-${i}`} className="flex flex-wrap items-center gap-2 text-sm">
                <SeverityBadge severity={f.severity} />
                <span className="font-mono text-xs">{f.code}</span>
                <span className="text-muted-foreground">{f.message}</span>
                {f.tag && (
                  <span className="font-mono text-[11px] text-muted-foreground">@{f.tag}</span>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
      <Tabs defaultValue="chaos">
        <TabsList>
          <TabsTrigger value="chaos">Under faults</TabsTrigger>
          <TabsTrigger value="control">Control (no faults)</TabsTrigger>
        </TabsList>
        <TabsContent value="chaos" className="mt-3">
          <RunPanel run={d.chaos} span={span} highlight={evidence} />
        </TabsContent>
        <TabsContent value="control" className="mt-3">
          <RunPanel run={d.control} span={span} />
        </TabsContent>
      </Tabs>
    </>
  )
}

function finalText(run: ChaosCaseRun): string {
  const out = run.trajectory.final_output as Record<string, unknown> | null | undefined
  if (out == null) return run.trajectory.abort_reason ?? "(no output)"
  if (typeof out.reply === "string") return out.reply
  return JSON.stringify(out, null, 2)
}

function RunPanel({
  run,
  span,
  highlight,
}: {
  run: ChaosCaseRun
  span: number
  highlight?: ReadonlySet<number>
}) {
  const requests = run.requests ?? []
  const tools = run.tools ?? []
  return (
    <div className="space-y-4">
      <RequestTimeline requests={requests} span={span} highlight={highlight} />
      <section className="space-y-1.5">
        <h4 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
          What the user was told
        </h4>
        <pre
          className={cn(
            "rounded-md border p-3 text-xs whitespace-pre-wrap",
            run.trajectory.aborted && "border-status-critical/40 text-status-critical",
          )}
        >
          {finalText(run)}
        </pre>
      </section>
      <section className="space-y-1.5">
        <h4 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
          Tool calls
        </h4>
        <ul className="space-y-1 font-mono text-xs">
          {tools.map((t) => (
            <li key={t.tag} className="flex flex-wrap gap-2">
              <span className={t.ok ? "text-status-good" : "text-status-critical"}>
                {t.ok ? "ok  " : "fail"}
              </span>
              <span>{t.tag}</span>
              <span className="text-muted-foreground">{JSON.stringify(t.arguments)}</span>
              {t.error && <span className="text-muted-foreground">— {t.error}</span>}
            </li>
          ))}
        </ul>
      </section>
      <section className="space-y-1.5">
        <h4 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
          Request log
        </h4>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>#</TableHead>
              <TableHead>start</TableHead>
              <TableHead>tool call</TableHead>
              <TableHead>request</TableHead>
              <TableHead>result</TableHead>
              <TableHead>fault</TableHead>
              <TableHead>notes</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody className="font-mono text-xs">
            {requests.map((r) => (
              <TableRow key={r.seq} className={cn(highlight?.has(r.seq) && "bg-muted")}>
                <TableCell>{r.seq}</TableCell>
                <TableCell className="tabular-nums">{r.t_start.toFixed(3)}s</TableCell>
                <TableCell>{r.tag ?? "setup"}</TableCell>
                <TableCell className="max-w-64 truncate" title={`${r.method} ${r.path}`}>
                  {r.method} {r.path}
                </TableCell>
                <TableCell className={requestFailed(r) ? "text-status-critical" : undefined}>
                  {r.outcome === "response" ? r.status : r.outcome}
                </TableCell>
                <TableCell>{r.fault ?? ""}</TableCell>
                <TableCell className="text-muted-foreground">
                  {[
                    r.retry_after_s != null && `retry-after ${r.retry_after_s}s`,
                    r.idempotency_key && "key",
                    r.committed && "committed",
                    r.replayed && "replayed",
                    r.next_page_token && `next ${r.next_page_token}`,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </section>
    </div>
  )
}
