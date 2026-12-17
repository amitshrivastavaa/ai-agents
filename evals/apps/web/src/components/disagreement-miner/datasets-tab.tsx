"use client"

import { Download, Loader2, Plus, Upload } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Field } from "@/components/redteam-fuzzer/fields"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Textarea } from "@/components/ui/textarea"
import type { DmIngestIn, DmIngestOut } from "@/lib/api/client"
import {
  exportDataset,
  useCreateSynthetic,
  useIngest,
  useMinerDatasets,
} from "@/lib/api/disagreement-miner"
import { formatDateTime } from "@/lib/format"

type Format = DmIngestIn["format"]

function download(name: string, text: string) {
  const type = name.endsWith(".csv") ? "text/csv" : "application/json"
  const url = URL.createObjectURL(new Blob([text], { type }))
  const a = document.createElement("a")
  a.href = url
  a.download = name
  a.click()
  URL.revokeObjectURL(url)
}

export function DatasetsTab() {
  const sets = useMinerDatasets()
  const synth = useCreateSynthetic()
  const [busy, setBusy] = useState<string>()

  const doExport = async (id: string, format: Format) => {
    setBusy(`${id}:${format}`)
    try {
      const out = await exportDataset(id, format)
      for (const [name, text] of Object.entries(out.files)) download(name, text)
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setBusy(undefined)
    }
  }

  return (
    <div className="space-y-4">
      <IngestCard />
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
          <div className="space-y-1.5">
            <CardTitle>Label sets</CardTitle>
            <CardDescription className="max-w-3xl">
              The synthetic set pairs generated procurement replies with a simulated five-person
              panel whose habits are known, so the miner can be checked against what was planted.
              Sets you import keep their own annotators; items without catalogue context can only be
              judged on what the reply text shows.
            </CardDescription>
          </div>
          <Button
            variant="outline"
            onClick={() =>
              synth.mutate(
                { items: 600, per_item: 3, seed: 7 },
                {
                  onSuccess: (s) =>
                    toast.success(`${s.id}: ${s.items} items, ${s.human_labels} labels`),
                  onError: (e) => toast.error(e.message),
                },
              )
            }
            disabled={synth.isPending}
          >
            {synth.isPending ? <Loader2 className="animate-spin" /> : <Plus />}
            Synthetic set
          </Button>
        </CardHeader>
        <CardContent>
          {sets.isPending ? (
            <TableSkeleton rows={3} />
          ) : sets.error ? (
            <QueryError error={sets.error} title="Could not load label sets" />
          ) : sets.data.length === 0 ? (
            <EmptyState title="No label sets yet">
              A study on the synthetic set creates one, or import your own above.
            </EmptyState>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Label set</TableHead>
                  <TableHead>Source</TableHead>
                  <TableHead className="text-right">Items</TableHead>
                  <TableHead className="text-right">Human labels</TableHead>
                  <TableHead className="text-right">Annotators</TableHead>
                  <TableHead className="text-right">Judge labels</TableHead>
                  <TableHead className="text-right">With context</TableHead>
                  <TableHead>Created</TableHead>
                  <TableHead>Export</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {sets.data.map((s) => (
                  <TableRow key={s.id}>
                    <TableCell>
                      <div className="font-medium">{s.name}</div>
                      <div className="font-mono text-xs text-muted-foreground">{s.id}</div>
                    </TableCell>
                    <TableCell className="text-xs">{s.source}</TableCell>
                    <TableCell className="text-right tabular-nums">{s.items}</TableCell>
                    <TableCell className="text-right tabular-nums">{s.human_labels}</TableCell>
                    <TableCell className="text-right tabular-nums">{s.annotators}</TableCell>
                    <TableCell className="text-right tabular-nums">{s.judge_labels}</TableCell>
                    <TableCell className="text-right tabular-nums">{s.with_context}</TableCell>
                    <TableCell className="text-xs">{formatDateTime(s.created_at)}</TableCell>
                    <TableCell>
                      <div className="flex gap-1">
                        {(["native", "csv", "label-studio"] as const).map((f) => (
                          <Button
                            key={f}
                            variant="ghost"
                            size="sm"
                            disabled={busy === `${s.id}:${f}`}
                            onClick={() => void doExport(s.id, f)}
                          >
                            <Download />
                            {f === "label-studio" ? "Label Studio" : f === "csv" ? "CSV" : "JSON"}
                          </Button>
                        ))}
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  )
}

function FileText({
  label,
  value,
  onChange,
  accept,
  placeholder,
}: {
  label: string
  value: string
  onChange: (v: string) => void
  accept: string
  placeholder: string
}) {
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs text-muted-foreground">{label}</span>
        <label className="cursor-pointer text-xs text-primary underline-offset-2 hover:underline">
          Load file…
          <input
            type="file"
            accept={accept}
            className="sr-only"
            aria-label={`${label} file`}
            onChange={async (e) => {
              const f = e.target.files?.[0]
              if (f) onChange(await f.text())
            }}
          />
        </label>
      </div>
      <Textarea
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        className="h-28 font-mono text-xs"
        aria-label={label}
      />
    </div>
  )
}

const HINTS: Record<Format, string> = {
  native:
    '{"items": [{"id", "scenario", "request", "reply"}], "human_labels": [{"item_id", "annotator_id", "criterion", "score", "confidence", "rationale"}]}',
  csv: "items.csv: id, request, reply (scenario optional). labels.csv: item_id, annotator_id, criterion, score, confidence, rationale.",
  "label-studio":
    "A Label Studio JSON export: data.item_id/request/reply; one choices (fail/partial/meets) or rating (1–3) per criterion, named after it; optional <criterion>_rationale text areas.",
}

function IngestCard() {
  const ingest = useIngest()
  const [name, setName] = useState("")
  const [format, setFormat] = useState<Format>("native")
  const [content, setContent] = useState("")
  const [labels, setLabels] = useState("")
  const [judge, setJudge] = useState("")
  const [result, setResult] = useState<DmIngestOut>()

  const submit = () =>
    ingest.mutate(
      {
        name: name.trim(),
        format,
        content,
        labels_csv: format === "csv" ? labels : null,
        judge_jsonl: judge.trim() ? judge : null,
      },
      {
        onSuccess: (r) => {
          setResult(r)
          toast.success(`${r.labelset.id}: ${r.labelset.human_labels} labels imported`)
        },
        onError: (e) => toast.error(e.message),
      },
    )

  return (
    <Card>
      <CardHeader>
        <CardTitle>Import labels</CardTitle>
        <CardDescription className="max-w-3xl">
          Scores may be 0/1/2 or fail/partial/meets, over the five criteria. Rows that cannot be
          read are skipped and listed, never silently dropped. Add your production judge&apos;s
          labels as JSON lines (<code>item_id, criterion, score, rationale</code>) to mine its
          disagreements as they are.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-end gap-3">
          <label className="space-y-1">
            <span className="block text-xs text-muted-foreground">Name</span>
            <Input
              className="w-56"
              value={name}
              onChange={(e) => setName(e.target.value)}
              aria-label="Name"
            />
          </label>
          <Field
            label="Format"
            value={format}
            onChange={(v) => setFormat(v as Format)}
            width="w-44"
            options={[
              { value: "native", label: "Native JSON" },
              { value: "csv", label: "CSV (two files)" },
              { value: "label-studio", label: "Label Studio JSON" },
            ]}
          />
        </div>
        <p className="text-xs text-muted-foreground">{HINTS[format]}</p>
        <div className="grid gap-3 lg:grid-cols-2">
          <FileText
            label={format === "csv" ? "items.csv" : "Export"}
            value={content}
            onChange={setContent}
            accept={format === "csv" ? ".csv,text/csv" : ".json,application/json"}
            placeholder={format === "csv" ? "id,request,reply" : "{ … }"}
          />
          {format === "csv" && (
            <FileText
              label="labels.csv"
              value={labels}
              onChange={setLabels}
              accept=".csv,text/csv"
              placeholder="item_id,annotator_id,criterion,score,confidence,rationale"
            />
          )}
          <FileText
            label="Judge labels (optional, JSON lines)"
            value={judge}
            onChange={setJudge}
            accept=".jsonl,.json,.txt"
            placeholder='{"item_id": "…", "criterion": "grounding", "score": 2, "rationale": "…"}'
          />
        </div>
        <Button
          onClick={submit}
          disabled={
            ingest.isPending ||
            !name.trim() ||
            !content.trim() ||
            (format === "csv" && !labels.trim())
          }
        >
          {ingest.isPending ? <Loader2 className="animate-spin" /> : <Upload />}
          Import
        </Button>
        {result && (
          <div className="space-y-1 rounded-md border p-3 text-sm">
            <div>
              <span className="font-mono">{result.labelset.id}</span>: {result.labelset.items}{" "}
              items, {result.labelset.human_labels} human labels from {result.labelset.annotators}{" "}
              annotators, {result.labelset.judge_labels} judge labels.
            </div>
            {(result.report.warnings ?? []).map((w) => (
              <div key={w} className="text-xs text-muted-foreground">
                {w}
              </div>
            ))}
            {result.report.skipped.length > 0 && (
              <details className="text-xs">
                <summary className="cursor-pointer">
                  {result.report.skipped.length} row(s) skipped
                </summary>
                <ul className="mt-1 max-h-40 space-y-0.5 overflow-y-auto font-mono">
                  {result.report.skipped.map((s, i) => (
                    <li key={`${s.where}-${i}`}>
                      {s.where}: {s.reason}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  )
}
