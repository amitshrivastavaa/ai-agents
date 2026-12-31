"use client"

import { CheckCircle2, Copy, XCircle } from "lucide-react"
import { toast } from "sonner"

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
import { type DatasetKey, useAudit, useManifest } from "@/lib/api/golden"

export function QualityTab({ dataset }: { dataset: DatasetKey }) {
  const manifest = useManifest(dataset)
  const audit = useAudit(dataset)
  if (manifest.isPending) return <TableSkeleton rows={6} />
  if (manifest.error) return <QueryError error={manifest.error} />
  const { pii, contamination } = manifest.data
  const cont = {
    ...contamination,
    exact_duplicates: contamination.exact_duplicates ?? [],
    near_duplicates: contamination.near_duplicates ?? [],
    references: contamination.references ?? [],
    reference_hits: contamination.reference_hits ?? [],
  }
  const piiTypes = Object.entries(pii.detected).sort((x, y) => y[1] - x[1])
  const groups = [
    ...cont.exact_duplicates.map((g) => ({ ...g, kind: "exact" })),
    ...cont.near_duplicates.map((g) => ({ ...g, kind: "near" })),
  ]

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Audit checks</CardTitle>
          <CardDescription>
            Run against the files on disk after integrity verification (SHA-256 of the cases file
            and the content fingerprint).
          </CardDescription>
        </CardHeader>
        <CardContent>
          {audit.isPending ? (
            <TableSkeleton rows={5} />
          ) : audit.error ? (
            <QueryError error={audit.error} />
          ) : (
            <ul className="divide-y">
              {audit.data.checks.map((c) => (
                <li key={c.name} className="flex items-start gap-3 py-2 text-sm">
                  {c.passed ? (
                    <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-status-good" aria-hidden />
                  ) : (
                    <XCircle className="mt-0.5 size-4 shrink-0 text-status-critical" aria-hidden />
                  )}
                  <div>
                    <div className="font-mono text-xs">
                      {c.name} <span className="sr-only">{c.passed ? "passed" : "failed"}</span>
                    </div>
                    <div className="text-muted-foreground">{c.detail}</div>
                    {(c.failures ?? []).length > 0 && (
                      <div className="mt-1 font-mono text-xs">{(c.failures ?? []).join(", ")}</div>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>PII scrubbing</CardTitle>
            <CardDescription>{pii.method}</CardDescription>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Type</TableHead>
                  <TableHead className="text-right">Spans replaced</TableHead>
                  <TableHead className="text-right">Residual</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {piiTypes.map(([t, n]) => (
                  <TableRow key={t}>
                    <TableCell className="font-mono text-xs">{t}</TableCell>
                    <TableCell className="text-right tabular-nums">{n}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {pii.residual[t] ?? 0}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <p className="mt-3 text-xs text-muted-foreground">
              {pii.cases_with_pii} cases contained PII before scrubbing. Detector recall is measured
              separately with <code>golden-dataset pii-bench</code>.
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Contamination</CardTitle>
            <CardDescription>
              {cont.candidates} candidates screened; {cont.reference_ngrams.toLocaleString()}{" "}
              distinct 13-grams indexed from {cont.references.length} reference files.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4 text-sm">
            <div>
              <h4 className="mb-1 font-medium">Duplicates removed ({groups.length} groups)</h4>
              {groups.length === 0 ? (
                <p className="text-muted-foreground">none</p>
              ) : (
                <ul className="space-y-1 font-mono text-xs">
                  {groups.map((g) => (
                    <li key={g.kept + g.dropped.join()}>
                      {g.kind} · kept {g.kept} · dropped {g.dropped.join(", ")} · J=
                      {g.similarity.toFixed(2)}
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <div>
              <h4 className="mb-1 font-medium">Reference overlap ({cont.reference_hits.length})</h4>
              {cont.reference_hits.length === 0 ? (
                <p className="text-muted-foreground">
                  No candidate shares a distinguishing 13-gram with the references.
                </p>
              ) : (
                <ul className="space-y-1 font-mono text-xs">
                  {cont.reference_hits.map((h) => (
                    <li key={h.candidate}>
                      {h.candidate} ({h.stratum}) · {h.overlapping_ngrams}/{h.total_ngrams} 13-grams
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <div>
              <h4 className="mb-1 font-medium">Canary</h4>
              <div className="flex items-start gap-2">
                <code className="flex-1 rounded bg-muted p-2 text-xs break-all">{cont.canary}</code>
                <Button
                  size="icon"
                  variant="ghost"
                  aria-label="Copy canary"
                  onClick={() =>
                    navigator.clipboard
                      .writeText(cont.canary)
                      .then(() => toast.success("Canary copied"))
                      .catch(() => toast.error("Clipboard unavailable"))
                  }
                >
                  <Copy className="size-4" />
                </Button>
              </div>
              <p className="mt-1 text-xs text-muted-foreground">
                Embedded in every case. Probe a model with{" "}
                <code>golden-dataset probe-canary --model &lt;id&gt;</code>.
              </p>
            </div>
            <details>
              <summary className="cursor-pointer font-medium">Reference sources</summary>
              <ul className="mt-2 space-y-1 font-mono text-xs">
                {cont.references.map((r) => (
                  <li key={r.path} className="flex justify-between gap-4">
                    <span>{r.path}</span>
                    <span className="text-muted-foreground">{r.sha256.slice(0, 12)}</span>
                  </li>
                ))}
              </ul>
            </details>
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
