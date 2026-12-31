"use client"

import { CheckCircle2, FileText, XCircle } from "lucide-react"

import { QueryError, TableSkeleton } from "@/components/app/query-state"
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
import type { FtPrereg, FtStudy } from "@/lib/api/client"
import { reportUrl, useFtPrereg } from "@/lib/api/framework-teardown"
import { formatDateTime } from "@/lib/format"
import { cn } from "@/lib/utils"

import { fmtInt, REFERENCE } from "./primitives"

export function MethodTab({ study }: { study: FtStudy | undefined }) {
  const prereg = useFtPrereg()
  return (
    <div className="space-y-4">
      {prereg.isPending ? (
        <TableSkeleton rows={4} />
      ) : prereg.error ? (
        <QueryError error={prereg.error} title="Could not load the pre-registration" />
      ) : (
        <PreregCard p={prereg.data} />
      )}
      {study && <DeterminismCard study={study} />}
      {study && (
        <Card>
          <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
            <div className="space-y-1.5">
              <CardTitle>Deviations from the plan</CardTitle>
              <CardDescription className="max-w-4xl">
                Every way the run differs from what was registered, stated with the study.
              </CardDescription>
            </div>
            <Button variant="outline" size="sm" asChild>
              <a href={reportUrl(study.id)} target="_blank" rel="noreferrer">
                <FileText />
                Report (Markdown)
              </a>
            </Button>
          </CardHeader>
          <CardContent>
            <ol className="list-decimal space-y-2 pl-5 text-sm">
              {study.deviations.map((d) => (
                <li key={d}>{d}</li>
              ))}
            </ol>
          </CardContent>
        </Card>
      )}
    </div>
  )
}

function Check({ ok, children }: { ok: boolean | null; children: React.ReactNode }) {
  return (
    <li className="flex items-start gap-2 text-sm">
      {ok ? (
        <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-status-good" />
      ) : (
        <XCircle
          className={cn(
            "mt-0.5 size-4 shrink-0",
            ok === false ? "text-status-critical" : "text-muted-foreground",
          )}
        />
      )}
      <span>{children}</span>
    </li>
  )
}

function PreregCard({ p }: { p: FtPrereg }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Pre-registration</CardTitle>
        <CardDescription className="max-w-4xl">
          The hypotheses, outcomes, sample sizes, tests and thresholds were committed before any
          confirmatory episode ran. The analysis code reads them from the plan; nothing here can be
          tuned after seeing results.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <ul className="space-y-1.5">
          <Check ok={p.matches}>
            The plan on disk hashes to the registered SHA-256{" "}
            <span className="font-mono text-xs break-all">{p.expected_sha256.slice(0, 16)}…</span>
          </Check>
          <Check ok={p.git_confirms_commit}>
            {p.git_confirms_commit == null
              ? "Git history not available here to confirm the commit"
              : `Git confirms it was committed in ${p.commit.slice(0, 7)}`}{" "}
            on {formatDateTime(p.committed_at)}
          </Check>
        </ul>
        {p.text && (
          <details>
            <summary className="cursor-pointer text-sm text-muted-foreground">
              Read the plan ({p.path})
            </summary>
            <pre className="mt-2 max-h-[32rem] overflow-auto rounded-md border bg-muted/40 p-3 text-xs whitespace-pre-wrap">
              {p.text}
            </pre>
          </details>
        )}
      </CardContent>
    </Card>
  )
}

function DeterminismCard({ study }: { study: FtStudy }) {
  const d = study.determinism
  return (
    <Card>
      <CardHeader>
        <CardTitle>Repeatability</CardTitle>
        <CardDescription className="max-w-4xl">
          {d.checked === 0
            ? "This study ran each episode once, so repeatability was not checked."
            : `Every episode ran twice from the same seed (${fmtInt(d.checked)} pairs). The reference loop must reproduce byte-identical trajectories. In the framework, differences on the checkpoint probes come from thread timing during resume, which is part of what E1 looks at.`}
        </CardDescription>
      </CardHeader>
      {d.checked > 0 && (
        <CardContent>
          <div className="w-0 min-w-full overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Probe</TableHead>
                  <TableHead>Runtime</TableHead>
                  <TableHead className="text-right">Pairs</TableHead>
                  <TableHead className="text-right">Trajectory differs</TableHead>
                  <TableHead className="text-right">Score differs</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(d.by_probe ?? []).map((c) => (
                  <TableRow key={`${c.probe}-${c.runtime}`}>
                    <TableCell>{c.probe}</TableCell>
                    <TableCell>
                      {c.runtime === REFERENCE ? "reference loop" : "framework"}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{fmtInt(c.checked)}</TableCell>
                    <TableCell
                      className={cn(
                        "text-right tabular-nums",
                        c.trajectory_mismatches > 0 && "font-medium",
                      )}
                    >
                      {fmtInt(c.trajectory_mismatches)}
                    </TableCell>
                    <TableCell
                      className={cn(
                        "text-right tabular-nums",
                        c.score_mismatches > 0 && "font-medium",
                      )}
                    >
                      {fmtInt(c.score_mismatches)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </CardContent>
      )}
    </Card>
  )
}
