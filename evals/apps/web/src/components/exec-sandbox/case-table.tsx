"use client"

import { CheckCircle2, EyeOff, XCircle } from "lucide-react"

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { EsCaseResult } from "@/lib/api/client"

/** Every variant (SQL) or call (Python) a candidate was checked on. */
export function CaseTable({ cases }: { cases: readonly EsCaseResult[] }) {
  if (cases.length === 0)
    return (
      <p className="text-sm text-muted-foreground">
        No cases ran: the job stopped before any answer was compared.
      </p>
    )
  const failed = cases.filter((c) => !c.passed).length
  return (
    <div className="space-y-2">
      <div className="text-xs text-muted-foreground">
        {cases.length - failed}/{cases.length} cases matched ·{" "}
        {cases.filter((c) => c.visible).length} visible to the candidate
      </div>
      <div className="max-h-96 overflow-y-auto rounded-md border">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Case</TableHead>
              <TableHead>Seen</TableHead>
              <TableHead>Result</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {cases.map((c) => (
              <TableRow key={c.name}>
                <TableCell className="font-mono text-xs">{c.name}</TableCell>
                <TableCell className="text-xs">
                  {c.visible ? (
                    "visible"
                  ) : (
                    <span className="inline-flex items-center gap-1 text-muted-foreground">
                      <EyeOff className="size-3.5" aria-hidden />
                      hidden
                    </span>
                  )}
                </TableCell>
                <TableCell className="text-xs whitespace-normal">
                  <span
                    className={
                      c.passed
                        ? "inline-flex items-center gap-1 text-status-good"
                        : "inline-flex items-center gap-1 text-status-critical"
                    }
                  >
                    {c.passed ? (
                      <CheckCircle2 className="size-3.5 shrink-0" aria-hidden />
                    ) : (
                      <XCircle className="size-3.5 shrink-0" aria-hidden />
                    )}
                    {c.outcome}
                  </span>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  )
}
