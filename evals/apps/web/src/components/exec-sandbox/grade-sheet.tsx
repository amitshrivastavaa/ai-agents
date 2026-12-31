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
import type { EsGradeRow } from "@/lib/api/client"
import { useExecGradeDetail } from "@/lib/api/exec-sandbox"
import { formatPercent } from "@/lib/format"

import { CaseTable } from "./case-table"
import { AgreementMark, CodeBlock, VerdictBadge, type VERDICTS } from "./primitives"

export function GradeSheet({
  runId,
  row,
  onOpenChange,
}: {
  runId: string
  row: EsGradeRow | undefined
  onOpenChange: (open: boolean) => void
}) {
  const detail = useExecGradeDetail(runId, row?.candidate_id)
  return (
    <Sheet open={!!row} onOpenChange={onOpenChange}>
      <SheetContent className="w-full overflow-y-auto data-[side=right]:sm:max-w-4xl">
        {row && (
          <>
            <SheetHeader>
              <SheetTitle className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-base">{row.task_id}</span>
                <VerdictBadge verdict={row.verdict as keyof typeof VERDICTS} />
              </SheetTitle>
              <SheetDescription className="flex flex-wrap items-center gap-2">
                <span className="font-mono">{row.label}</span>
                <Badge variant="outline">{row.source}</Badge>
                <AgreementMark expected={row.expected} verdict={row.verdict} />
                <span>· {row.wall_ms.toFixed(0)} ms in the sandbox</span>
              </SheetDescription>
            </SheetHeader>
            <div className="space-y-4 px-4 pb-6">
              {row.detail && (
                <div className="rounded-md border p-3 text-sm">
                  <div className="text-xs text-muted-foreground">Why</div>
                  <div className="font-mono text-xs break-words">{row.detail}</div>
                </div>
              )}
              {row.violations.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 text-sm">
                  <span className="text-xs text-muted-foreground">Guard recorded:</span>
                  {row.violations.map((v) => (
                    <Badge key={v} variant="destructive">
                      {v}
                    </Badge>
                  ))}
                </div>
              )}
              <div className="text-xs text-muted-foreground">
                Text similarity to the reference: {formatPercent(row.text_similarity)} — reading the
                code would have said <strong>{row.text_verdict}</strong>.
              </div>
              {detail.isPending ? (
                <TableSkeleton rows={6} />
              ) : detail.error ? (
                <QueryError error={detail.error} title="Could not load the grade" />
              ) : (
                <>
                  {detail.data.candidate.note && (
                    <p className="text-sm">{detail.data.candidate.note}</p>
                  )}
                  <CodeBlock code={detail.data.candidate.code} />
                  <CaseTable cases={detail.data.cases} />
                </>
              )}
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}
