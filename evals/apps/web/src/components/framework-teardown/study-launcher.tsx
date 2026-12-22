"use client"

import { Loader2, Play } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { toast } from "sonner"

import { Field } from "@/components/redteam-fuzzer/fields"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Progress } from "@/components/ui/progress"
import type { FtOverview } from "@/lib/api/client"
import { useFtJob, useStartStudy } from "@/lib/api/framework-teardown"
import { cn } from "@/lib/utils"

import { fmtInt } from "./primitives"

const SCALES = [
  { value: "0.05", label: "5% (a few minutes)" },
  { value: "0.1", label: "10%" },
  { value: "0.25", label: "25%" },
  { value: "1", label: "Full design (confirmatory, hours)" },
]

function Choice({
  on,
  onToggle,
  title,
  detail,
}: {
  on: boolean
  onToggle: () => void
  title: string
  detail?: string
}) {
  return (
    <label
      className={cn(
        "flex cursor-pointer items-start gap-2 rounded-md border p-2.5 text-sm",
        on && "border-foreground/40 bg-muted/50",
      )}
    >
      <input type="checkbox" className="mt-1" checked={on} onChange={onToggle} />
      <span className="space-y-0.5">
        <span className="block font-medium">{title}</span>
        {detail && <span className="block text-xs text-muted-foreground">{detail}</span>}
      </span>
    </label>
  )
}

export function StudyLauncher({
  overview,
  onFinished,
}: {
  overview: FtOverview
  onFinished: (id: string) => void
}) {
  const start = useStartStudy()
  const job = useFtJob()
  const primary = overview.environments.find((e) => e.primary)?.spec.key ?? "1.7.1"
  const [envs, setEnvs] = useState<string[]>([primary])
  const [probes, setProbes] = useState<string[]>(overview.probes.map((p) => p.id))
  const [scale, setScale] = useState("0.05")
  const [determinism, setDeterminism] = useState(true)
  const toggle = (list: string[], set: (v: string[]) => void, id: string) =>
    set(list.includes(id) ? list.filter((x) => x !== id) : [...list, id])

  // Open the study once the job that this page is watching finishes.
  const watched = useRef<string | null>(null)
  const state = job.data?.state
  useEffect(() => {
    if (!job.data) return
    if (state === "running") watched.current = job.data.study_id ?? null
    else if (watched.current && state === "done" && job.data.study_id) {
      onFinished(job.data.study_id)
      toast.success("Study finished")
      watched.current = null
    } else if (watched.current && state === "failed") {
      toast.error(job.data.error ?? "The study failed")
      watched.current = null
    }
  }, [state, job.data, onFinished])

  const running = state === "running"
  const perPass = Math.round(
    Number(scale) *
      envs.length *
      overview.probes.filter((p) => probes.includes(p.id)).reduce((s, p) => s + p.episodes, 0),
  )
  const unbuilt = envs.filter((e) => !overview.environments.find((x) => x.spec.key === e)?.built)

  return (
    <Card>
      <CardHeader>
        <CardTitle>New study</CardTitle>
        <CardDescription className="max-w-3xl">
          Runs the chosen probes on each version and on the reference loop, then analyses the result
          with the pre-registered tests. Only the full design on every pre-registered version counts
          as confirmatory; anything smaller is exploration and uses its own seeds.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <fieldset className="space-y-2">
          <legend className="text-xs text-muted-foreground">Versions</legend>
          <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
            {overview.environments.map((e) => (
              <Choice
                key={e.spec.key}
                on={envs.includes(e.spec.key)}
                onToggle={() => toggle(envs, setEnvs, e.spec.key)}
                title={`langchain ${e.spec.key}${e.primary ? " (primary)" : ""}`}
                detail={
                  e.built
                    ? `installed · langgraph ${e.built.packages?.langgraph ?? "?"}`
                    : "not installed yet: needs network access to PyPI"
                }
              />
            ))}
          </div>
        </fieldset>
        <fieldset className="space-y-2">
          <legend className="text-xs text-muted-foreground">Probes</legend>
          <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
            {overview.probes.map((p) => (
              <Choice
                key={p.id}
                on={probes.includes(p.id)}
                onToggle={() => toggle(probes, setProbes, p.id)}
                title={`${p.hypothesis} · ${p.title}`}
                detail={`${p.arms.length} arms${p.confirmatory ? "" : " · exploratory"}`}
              />
            ))}
          </div>
        </fieldset>
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Scale" value={scale} onChange={setScale} width="w-64" options={SCALES} />
          <label className="flex h-9 items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={determinism}
              onChange={() => setDeterminism((v) => !v)}
            />
            Run twice to check repeatability
          </label>
          <Button
            disabled={running || start.isPending || probes.length === 0}
            onClick={() =>
              start.mutate(
                { name: "", envs, probes, scale: Number(scale), determinism, workers: 4 },
                {
                  onSuccess: (j) => {
                    watched.current = j.study_id ?? null
                  },
                  onError: (e) => toast.error(e.message),
                },
              )
            }
          >
            {running || start.isPending ? <Loader2 className="animate-spin" /> : <Play />}
            {running ? "Running…" : "Start study"}
          </Button>
          <span className="text-xs text-muted-foreground">
            ≈{fmtInt(perPass)} framework episodes per pass
          </span>
        </div>
        {unbuilt.length > 0 && (
          <p className="text-xs text-muted-foreground">
            {unbuilt.map((e) => `langchain ${e}`).join(", ")} will be installed first, from PyPI,
            resolved as of its pinned date.
          </p>
        )}
        {job.data && running && (
          <div className="space-y-1.5" aria-live="polite">
            <div className="flex justify-between text-xs text-muted-foreground">
              <span>
                {job.data.phase ?? "starting"} ·{" "}
                <span className="font-mono">{job.data.study_id}</span>
              </span>
              <span className="tabular-nums">
                {fmtInt(job.data.done)} / {fmtInt(job.data.total)}
              </span>
            </div>
            <Progress
              value={job.data.total ? (100 * job.data.done) / job.data.total : 0}
              aria-label="Study progress"
            />
          </div>
        )}
        {job.data?.state === "failed" && (
          <Alert variant="destructive">
            <AlertTitle>The last study failed</AlertTitle>
            <AlertDescription className="font-mono text-xs break-all">
              {job.data.error}
            </AlertDescription>
          </Alert>
        )}
      </CardContent>
    </Card>
  )
}
