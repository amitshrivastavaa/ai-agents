"use client"

import { Lock } from "lucide-react"
import { useDeferredValue, useState } from "react"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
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
import type { CaseOut } from "@/lib/api/client"
import { type CaseFilters, type DatasetKey, useCases, useManifest } from "@/lib/api/golden"

const PAGE = 25
const ALL = "__all__"

type Split = NonNullable<CaseFilters["split"]>
type Difficulty = NonNullable<CaseFilters["difficulty"]>

function FilterSelect({
  label,
  value,
  options,
  onChange,
}: {
  label: string
  value: string | undefined
  options: readonly string[]
  onChange: (v: string | undefined) => void
}) {
  return (
    <Select value={value ?? ALL} onValueChange={(v) => onChange(v === ALL ? undefined : v)}>
      <SelectTrigger className="w-40" aria-label={label}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={ALL}>All {label.toLowerCase()}</SelectItem>
        {options.map((o) => (
          <SelectItem key={o} value={o}>
            {o}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

export function CasesTab({ dataset }: { dataset: DatasetKey }) {
  const manifest = useManifest(dataset)
  const [split, setSplit] = useState<Split>()
  const [category, setCategory] = useState<string>()
  const [difficulty, setDifficulty] = useState<Difficulty>()
  const [query, setQuery] = useState("")
  const [offset, setOffset] = useState(0)
  const [open, setOpen] = useState<CaseOut>()
  const q = useDeferredValue(query.trim())

  const filters: CaseFilters = { split, category, difficulty, q, offset, limit: PAGE }
  const cases = useCases(dataset, filters)
  const categories = manifest.data?.config.categories ?? []
  const reset =
    <T,>(set: (v: T) => void) =>
    (v: T) => {
      set(v)
      setOffset(0)
    }

  return (
    <Card>
      <CardContent className="space-y-4 pt-6">
        <div className="flex flex-wrap gap-2">
          <Input
            className="w-64"
            placeholder="Search id or text…"
            value={query}
            onChange={(e) => reset(setQuery)(e.target.value)}
            aria-label="Search cases"
          />
          <FilterSelect
            label="Splits"
            value={split}
            options={["dev", "test", "holdout"]}
            onChange={(v) => reset(setSplit)(v as Split | undefined)}
          />
          <FilterSelect
            label="Categories"
            value={category}
            options={categories}
            onChange={reset(setCategory)}
          />
          <FilterSelect
            label="Difficulties"
            value={difficulty}
            options={["easy", "medium", "hard"]}
            onChange={(v) => reset(setDifficulty)(v as Difficulty | undefined)}
          />
        </div>

        {cases.isPending ? (
          <TableSkeleton rows={8} />
        ) : cases.error ? (
          <QueryError error={cases.error} title="Could not load cases" />
        ) : cases.data.total === 0 ? (
          <EmptyState title="No cases match these filters" />
        ) : (
          <>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Case</TableHead>
                  <TableHead>Stratum</TableHead>
                  <TableHead>Split</TableHead>
                  <TableHead>Answer</TableHead>
                  <TableHead>Tags</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {cases.data.items.map((c) => (
                  <TableRow
                    key={c.id}
                    className="cursor-pointer"
                    onClick={() => setOpen(c)}
                    onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && setOpen(c)}
                    tabIndex={0}
                    aria-label={`Open case ${c.id}`}
                  >
                    <TableCell className="font-mono text-xs">{c.id}</TableCell>
                    <TableCell className="font-mono text-xs">
                      {c.strata.category}/{c.strata.difficulty}
                    </TableCell>
                    <TableCell>
                      <SplitBadge c={c} />
                    </TableCell>
                    <TableCell className="text-xs">
                      {c.expected ? String(c.expected.answer_type) : "—"}
                    </TableCell>
                    <TableCell className="space-x-1">
                      {(c.strata.tags ?? []).map((t) => (
                        <Badge key={t} variant="outline" className="font-normal">
                          {t}
                        </Badge>
                      ))}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <div className="flex items-center justify-between text-sm text-muted-foreground">
              <span className="tabular-nums">
                {offset + 1}–{Math.min(offset + PAGE, cases.data.total)} of {cases.data.total}
              </span>
              <div className="flex gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={offset === 0}
                  onClick={() => setOffset(Math.max(0, offset - PAGE))}
                >
                  Previous
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={offset + PAGE >= cases.data.total}
                  onClick={() => setOffset(offset + PAGE)}
                >
                  Next
                </Button>
              </div>
            </div>
          </>
        )}
      </CardContent>
      <CaseSheet c={open} onClose={() => setOpen(undefined)} />
    </Card>
  )
}

function SplitBadge({ c }: { c: CaseOut }) {
  return (
    <Badge variant={c.split === "holdout" ? "secondary" : "outline"} className="gap-1">
      {c.redacted && <Lock className="size-3" aria-hidden />}
      {c.split}
    </Badge>
  )
}

function Json({ value }: { value: unknown }) {
  return (
    <pre className="overflow-x-auto rounded-md bg-muted p-3 font-mono text-xs leading-relaxed">
      {JSON.stringify(value, null, 2)}
    </pre>
  )
}

function CaseSheet({ c, onClose }: { c: CaseOut | undefined; onClose: () => void }) {
  const harness = c?.context
    ? Object.fromEntries(Object.entries(c.context).filter(([k]) => k.startsWith("_")))
    : {}
  const visible = c?.context
    ? Object.fromEntries(Object.entries(c.context).filter(([k]) => !k.startsWith("_")))
    : {}
  return (
    <Sheet open={!!c} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full sm:max-w-2xl">
        {c && (
          <>
            <SheetHeader>
              <SheetTitle className="font-mono text-sm">{c.id}</SheetTitle>
              <SheetDescription className="flex flex-wrap items-center gap-2">
                <SplitBadge c={c} />
                <span className="font-mono text-xs">
                  {c.strata.category}/{c.strata.difficulty}
                </span>
                <span className="text-xs">{String(c.provenance.source)}</span>
              </SheetDescription>
            </SheetHeader>
            <div className="min-w-0 flex-1 overflow-y-auto px-4">
              {c.redacted ? (
                <EmptyState title="Holdout case — contents redacted">
                  The holdout split is never shown so it cannot be tuned against. Set{" "}
                  <code>EVALKIT_EXPOSE_HOLDOUT=true</code> on the API to lift this for audits.
                </EmptyState>
              ) : (
                <div className="space-y-5 pb-8">
                  <section className="space-y-2">
                    <h3 className="text-sm font-medium">Input (as the agent sees it)</h3>
                    <pre className="rounded-md border p-3 font-sans text-sm leading-relaxed break-words whitespace-pre-wrap">
                      {c.input}
                    </pre>
                  </section>
                  {Object.keys(visible).length > 0 && (
                    <section className="space-y-2">
                      <h3 className="text-sm font-medium">Agent-visible context</h3>
                      <Json value={visible} />
                    </section>
                  )}
                  <section className="space-y-2">
                    <h3 className="text-sm font-medium">Expected (oracle)</h3>
                    <Json value={c.expected} />
                  </section>
                  <section className="space-y-2">
                    <h3 className="text-sm font-medium">
                      Harness metadata (never shown to agents)
                    </h3>
                    <Json value={harness} />
                  </section>
                  <section className="space-y-2">
                    <h3 className="text-sm font-medium">Provenance</h3>
                    <Json value={c.provenance} />
                  </section>
                </div>
              )}
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}
