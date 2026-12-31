"use client"

import { useState } from "react"

import { FilterSelect } from "@/components/app/filter-select"
import { QueryError, TableSkeleton } from "@/components/app/query-state"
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
import type { EsOverview, EsTask } from "@/lib/api/client"
import { useExecTasks } from "@/lib/api/exec-sandbox"

import { KindBadge } from "./primitives"

export function SuiteTab({ overview }: { overview: EsOverview }) {
  const tasks = useExecTasks()
  if (tasks.isPending) return <TableSkeleton rows={8} />
  if (tasks.error) return <QueryError error={tasks.error} title="Could not load tasks" />
  return <SuiteTable tasks={tasks.data} overview={overview} />
}

export function SuiteTable({
  tasks,
  overview,
}: {
  tasks: readonly EsTask[]
  overview: EsOverview
}) {
  const [kind, setKind] = useState<string>()
  const rows = tasks.filter((t) => !kind || t.kind === kind)
  return (
    <Card>
      <CardHeader>
        <CardTitle>Task suite</CardTitle>
        <CardDescription className="max-w-3xl">
          {overview.tasks.sql ?? 0} SQL questions over the procurement warehouse and{" "}
          {overview.tasks.python ?? 0} Python functions from the procurement domain. Each has a
          reference, at least one correct answer written differently (so text similarity cannot be
          what passes it) and the bugs a model really writes. Export the suite as an evalkit dataset
          with <code>uv run exec-sandbox export-dataset</code>.
        </CardDescription>
        <div className="pt-2">
          <FilterSelect label="Kinds" value={kind} options={["sql", "python"]} onChange={setKind} />
        </div>
      </CardHeader>
      <CardContent>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Task</TableHead>
              <TableHead>Question</TableHead>
              <TableHead>Checks</TableHead>
              <TableHead className="text-right">Alternatives</TableHead>
              <TableHead className="text-right">Written bugs</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((t) => (
              <TableRow key={t.id} className="align-top">
                <TableCell className="whitespace-normal">
                  <div className="flex items-center gap-1.5">
                    <KindBadge kind={t.kind} />
                    <span className="font-medium">{t.title}</span>
                  </div>
                  <div className="font-mono text-xs text-muted-foreground">{t.id}</div>
                </TableCell>
                <TableCell className="max-w-xl text-xs whitespace-normal">{t.summary}</TableCell>
                <TableCell className="space-y-1 space-x-1 whitespace-normal">
                  {t.kind === "sql" && (
                    <Badge variant="outline" className="text-[11px]">
                      {t.ordered ? "ordered" : "any order"}
                    </Badge>
                  )}
                  {(t.tags ?? []).map((tag) => (
                    <Badge key={tag} variant="secondary" className="text-[11px]">
                      {tag}
                    </Badge>
                  ))}
                </TableCell>
                <TableCell className="text-right tabular-nums">{t.alternatives}</TableCell>
                <TableCell className="text-right tabular-nums">{t.bugs}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  )
}
