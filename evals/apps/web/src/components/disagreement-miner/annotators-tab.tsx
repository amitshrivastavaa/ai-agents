"use client"

import { AlertTriangle } from "lucide-react"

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
import type { DmOverview, DmStudyOut } from "@/lib/api/client"
import { formatPercent } from "@/lib/format"

import { fmtK } from "./primitives"

export function AnnotatorsTab({ study, overview }: { study: DmStudyOut; overview: DmOverview }) {
  const panel = Object.fromEntries(overview.panel.map((p) => [p.id, p]))
  const synthetic = study.source === "synthetic"
  const rows = [...study.annotators].sort(
    (a, b) => (b.agreement_with_others ?? -1) - (a.agreement_with_others ?? -1),
  )
  return (
    <Card>
      <CardHeader>
        <CardTitle>Annotators</CardTitle>
        <CardDescription className="max-w-3xl">
          How often each annotator matches the majority of the <em>other</em> annotators on the same
          cell, over every item in the study. Someone well below the panel&apos;s typical agreement
          is flagged: their labels may be noise, or they may hold a different policy. Look at their
          rationales in the explorer before discounting them.
          {synthetic &&
            " On the synthetic set, the habits each simulated annotator was given are shown, so you can check the flag against the truth."}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Annotator</TableHead>
              <TableHead className="text-right">Labels</TableHead>
              <TableHead className="w-56">Agreement with others</TableHead>
              <TableHead className="text-right">κ with others</TableHead>
              <TableHead className="text-right">κ with judge (v1)</TableHead>
              {synthetic && <TableHead>Simulated as</TableHead>}
              <TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((a) => {
              const p = panel[a.annotator_id]
              const v = a.agreement_with_others
              return (
                <TableRow key={a.annotator_id} className="align-top">
                  <TableCell className="font-mono text-xs">{a.annotator_id}</TableCell>
                  <TableCell className="text-right tabular-nums">{a.labels}</TableCell>
                  <TableCell>
                    {v == null ? (
                      "–"
                    ) : (
                      <div className="flex items-center gap-2">
                        <div className="relative h-1.5 w-32 rounded-full bg-viz-grid" aria-hidden>
                          <div
                            className="absolute inset-y-0 left-0 rounded-full bg-viz-1"
                            style={{ width: `${v * 100}%` }}
                          />
                        </div>
                        <span className="tabular-nums">{formatPercent(v)}</span>
                      </div>
                    )}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {fmtK(a.kappa_with_others)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {fmtK(a.kappa_with_judge)}
                  </TableCell>
                  {synthetic && (
                    <TableCell className="max-w-xs text-xs whitespace-normal text-muted-foreground">
                      {p ? (
                        <>
                          <span className="text-foreground">{p.role}</span> · careless{" "}
                          {formatPercent(p.careless)}, harsher {formatPercent(p.strict)}, softer{" "}
                          {formatPercent(p.lenient)} on partials; deadline view: {p.deadline_view}
                        </>
                      ) : (
                        "–"
                      )}
                    </TableCell>
                  )}
                  <TableCell>
                    {a.flagged && (
                      <Badge
                        variant="outline"
                        className="gap-1 border-status-critical/40 text-status-critical"
                      >
                        <AlertTriangle aria-hidden />
                        flagged
                      </Badge>
                    )}
                  </TableCell>
                </TableRow>
              )
            })}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  )
}
