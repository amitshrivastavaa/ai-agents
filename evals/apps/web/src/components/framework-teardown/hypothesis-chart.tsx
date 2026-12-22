"use client"

import { useState } from "react"

import { IntervalChart, type IntervalRow } from "@/components/judge-panel/interval-chart"
import { Button } from "@/components/ui/button"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { FtHypothesis, FtTest } from "@/lib/api/client"

import { DecisionBadge, envLabel, fmtP, fmtPct, fmtPts, fmtRate, OUTCOME_LABEL } from "./primitives"

/** Every test of a hypothesis: the primary version first, then each replication. */
export const testsOf = (h: FtHypothesis) => [h.primary, ...h.replications]

const usable = (t: FtTest) => t.decision !== "not_applicable" && t.decision !== "harness_error"

/**
 * H1 is a difference test, so it plots the framework-minus-reference difference against the
 * pre-registered −20-point line. The rest plot both arms' rates against their threshold.
 */
export function HypothesisChart({ h }: { h: FtHypothesis }) {
  const [table, setTable] = useState(false)
  const tests = testsOf(h)
  const isDiff = h.primary.threshold_kind === "difference"
  const outcome = OUTCOME_LABEL[h.primary.outcome] ?? h.primary.outcome
  const rows: IntervalRow[] = tests.map((t) => {
    const label = `${envLabel(t.env)}${t === h.primary ? " (primary)" : ""}`
    if (!usable(t)) return { key: t.env, label, points: [], note: t.decision.replace("_", " ") }
    if (isDiff)
      return {
        key: t.env,
        label,
        points: t.difference
          ? [
              {
                value: t.difference.value,
                lower: t.difference.lower,
                upper: t.difference.upper,
                style: "solid",
                label: "framework − reference",
              },
            ]
          : [],
      }
    return {
      key: t.env,
      label,
      points: [
        {
          value: t.control.value ?? 0,
          lower: t.control.lower ?? undefined,
          upper: t.control.upper ?? undefined,
          style: "hollow",
          label: `reference loop (${t.control.k}/${t.control.n})`,
        },
        {
          value: t.treatment.value ?? 0,
          lower: t.treatment.lower ?? undefined,
          upper: t.treatment.upper ?? undefined,
          style: "solid",
          label: `framework (${t.treatment.k}/${t.treatment.n})`,
        },
      ],
    }
  })
  const reference = isDiff ? -h.primary.threshold : h.primary.threshold
  const referenceLabel = isDiff
    ? `threshold ${fmtPts(reference)}`
    : h.primary.decision.startsWith("equivalence")
      ? `margin ${fmtPct(reference)}`
      : `threshold ${fmtPct(reference)}`

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
          {isDiff ? (
            <span className="flex items-center gap-1.5">
              <span className="size-2.5 rounded-full bg-viz-1" />
              {outcome}: framework minus reference loop (95% Newcombe interval)
            </span>
          ) : (
            <>
              <span className="flex items-center gap-1.5">
                <span className="size-2.5 rounded-full border-2 border-muted-foreground bg-background" />
                reference loop
              </span>
              <span className="flex items-center gap-1.5">
                <span className="size-2.5 rounded-full bg-viz-1" />
                framework
              </span>
              <span>rate of “{outcome}”, 95% Wilson interval</span>
            </>
          )}
        </div>
        <Button
          variant="outline"
          size="sm"
          aria-pressed={table}
          onClick={() => setTable((v) => !v)}
        >
          {table ? "Show chart" : "Show table"}
        </Button>
      </div>
      {table ? (
        <TestsTable tests={tests} />
      ) : (
        <IntervalChart
          rows={rows}
          reference={reference}
          referenceLabel={referenceLabel}
          format={isDiff ? fmtPts : (v) => fmtPct(v)}
          domain={isDiff ? [-1.05, 0.3] : [-0.03, 1.08]}
          ariaLabel={`${h.id}: ${outcome} by langchain version, framework against the reference loop`}
        />
      )}
    </div>
  )
}

export function TestsTable({ tests }: { tests: readonly FtTest[] }) {
  return (
    <div className="w-0 min-w-full overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Version</TableHead>
            <TableHead className="text-right">Framework</TableHead>
            <TableHead className="text-right">Reference</TableHead>
            <TableHead className="text-right">Difference</TableHead>
            <TableHead className="text-right">95% interval</TableHead>
            <TableHead className="text-right">p</TableHead>
            <TableHead className="text-right">p (Holm)</TableHead>
            <TableHead>Decision</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {tests.map((t) => (
            <TableRow key={t.env}>
              <TableCell className="whitespace-nowrap">{envLabel(t.env)}</TableCell>
              <TableCell className="text-right tabular-nums">{fmtRate(t.treatment)}</TableCell>
              <TableCell className="text-right tabular-nums">{fmtRate(t.control)}</TableCell>
              <TableCell className="text-right tabular-nums">
                {fmtPts(t.difference?.value)}
              </TableCell>
              <TableCell className="text-right text-xs whitespace-nowrap text-muted-foreground tabular-nums">
                {t.difference
                  ? `[${fmtPts(t.difference.lower)}, ${fmtPts(t.difference.upper)}]`
                  : ""}
              </TableCell>
              <TableCell className="text-right tabular-nums">{fmtP(t.p_value)}</TableCell>
              <TableCell className="text-right tabular-nums">{fmtP(t.p_holm)}</TableCell>
              <TableCell>
                <DecisionBadge decision={t.decision} />
                {t.note && (
                  <p className="mt-1 max-w-sm text-xs whitespace-normal text-muted-foreground">
                    {t.note}
                  </p>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}
