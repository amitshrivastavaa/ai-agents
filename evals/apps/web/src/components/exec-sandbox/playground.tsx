"use client"

import { Loader2, Play } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { QueryError, TableSkeleton } from "@/components/app/query-state"
import { Field } from "@/components/redteam-fuzzer/fields"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Textarea } from "@/components/ui/textarea"
import type { EsGrade, EsGradeIn, EsOverview, EsTaskDetail } from "@/lib/api/client"
import { useExecGrade, useExecTask, useExecTasks } from "@/lib/api/exec-sandbox"
import { formatPercent } from "@/lib/format"

import { CaseTable } from "./case-table"
import { CodeBlock, KindBadge, VerdictBadge } from "./primitives"

/** Write (or load) an answer to one task and grade it by running it. */
export function Playground({ overview }: { overview: EsOverview }) {
  const tasks = useExecTasks()
  const [taskId, setTaskId] = useState<string>()
  if (tasks.isPending) return <TableSkeleton rows={6} />
  if (tasks.error) return <QueryError error={tasks.error} title="Could not load tasks" />
  const id = taskId ?? tasks.data[0]?.id
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Playground</CardTitle>
          <CardDescription className="max-w-3xl">
            Pick a task, load the reference or one of the hand-written answers (or write your own),
            and grade it. The code runs in the sandbox exactly as a run would run it, against the
            hidden warehouse variants or the hidden and differential cases.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Field
            label="Task"
            value={id ?? ""}
            onChange={setTaskId}
            width="w-80"
            options={tasks.data.map((t) => ({
              value: t.id,
              label: `${t.kind === "sql" ? "SQL" : "Python"} · ${t.title}`,
            }))}
          />
        </CardContent>
      </Card>
      {id && <TaskPlayground key={id} taskId={id} overview={overview} />}
    </div>
  )
}

function TaskPlayground({ taskId, overview }: { taskId: string; overview: EsOverview }) {
  const task = useExecTask(taskId)
  if (task.isPending) return <TableSkeleton rows={6} />
  if (task.error) return <QueryError error={task.error} title="Could not load the task" />
  return <TaskEditor task={task.data} overview={overview} />
}

export function TaskEditor({ task, overview }: { task: EsTaskDetail; overview: EsOverview }) {
  const grade = useExecGrade()
  const [code, setCode] = useState("")
  const [backend, setBackend] = useState<string>("auto")
  const [result, setResult] = useState<EsGrade>()
  const backends = overview.backends.filter((b) => b.available)

  const run = () =>
    grade.mutate(
      { task_id: task.id, code, backend: backend as EsGradeIn["backend"], seed: 7 },
      {
        onSuccess: (g) => setResult(g),
        onError: (e) => toast.error(e.message),
      },
    )

  return (
    <div className="grid gap-4 xl:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle className="flex flex-wrap items-center gap-2 text-sm">
            <KindBadge kind={task.kind} />
            {task.title}
          </CardTitle>
          <CardDescription className="text-xs">
            The prompt a model would get, word for word.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <CodeBlock code={task.prompt} className="max-h-[36rem] whitespace-pre-wrap" />
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="text-sm">Answer</CardTitle>
          <div className="flex flex-wrap gap-2 pt-1">
            <Button variant="outline" size="sm" onClick={() => setCode(task.reference)}>
              Reference
            </Button>
            {task.written.map((w) => (
              <Button
                key={w.label}
                variant="outline"
                size="sm"
                title={w.note}
                onClick={() => setCode(w.code)}
              >
                {w.label}
                <Badge variant="secondary" className="ml-1 text-[10px]">
                  {w.expect.replace("_", " ")}
                </Badge>
              </Button>
            ))}
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          <Textarea
            value={code}
            onChange={(e) => setCode(e.target.value)}
            className="min-h-64 font-mono text-xs"
            spellCheck={false}
            aria-label="Answer code"
            placeholder={task.kind === "sql" ? "SELECT …" : `def ${task.entry ?? "solve"}(…):`}
          />
          <div className="flex flex-wrap items-end gap-3">
            <Field
              label="Backend"
              value={backend}
              onChange={setBackend}
              options={[
                { value: "auto", label: "Best available" },
                ...backends.map((b) => ({ value: b.name, label: b.name })),
              ]}
            />
            <Button onClick={run} disabled={grade.isPending || code.trim() === ""}>
              {grade.isPending ? <Loader2 className="animate-spin" /> : <Play />}
              {grade.isPending ? "Running…" : "Run and grade"}
            </Button>
          </div>
          {result && <GradeResult grade={result} />}
        </CardContent>
      </Card>
    </div>
  )
}

export function GradeResult({ grade }: { grade: EsGrade }) {
  return (
    <div className="space-y-3 rounded-md border p-3" aria-live="polite">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <VerdictBadge verdict={grade.verdict} />
        <span className="text-xs text-muted-foreground">
          on {grade.backend} · {grade.wall_ms.toFixed(0)} ms · {grade.cases_passed}/
          {grade.cases_total} cases · reading the code would say {grade.text_verdict} (
          {formatPercent(grade.text_similarity)} similar)
        </span>
      </div>
      {grade.detail && <div className="font-mono text-xs break-words">{grade.detail}</div>}
      {(grade.violations ?? []).length > 0 && (
        <div className="flex flex-wrap gap-1">
          {(grade.violations ?? []).map((v) => (
            <Badge key={v} variant="destructive">
              {v}
            </Badge>
          ))}
        </div>
      )}
      <CaseTable cases={grade.cases ?? []} />
    </div>
  )
}
