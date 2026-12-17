"use client"

import { Loader2, Play } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { Field } from "@/components/redteam-fuzzer/fields"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import type { EsOverview, EsRunIn } from "@/lib/api/client"
import { useStartExecRun } from "@/lib/api/exec-sandbox"

const LIVE = "live"

/** Choose what to grade (the labelled pool, a scripted profile or a live model) and where. */
export function RunLauncher({
  overview,
  onStarted,
}: {
  overview: EsOverview
  onStarted: (id: string) => void
}) {
  const start = useStartExecRun()
  const [source, setSource] = useState("pool")
  const [model, setModel] = useState("")
  const [backend, setBackend] = useState<string>("auto")
  const [kinds, setKinds] = useState("both")
  const [seed, setSeed] = useState("")

  const available = overview.backends.filter((b) => b.available)
  const launch = () => {
    const src = source === LIVE ? `live:${model.trim()}` : source
    start.mutate(
      {
        source: src,
        backend: backend as EsRunIn["backend"],
        kinds: kinds === "both" ? ["sql", "python"] : [kinds as "sql" | "python"],
        seed: seed.trim() === "" ? null : Number(seed),
      },
      {
        onSuccess: (r) => {
          const acc = r.metrics.execution_accuracy
          toast.success(
            `${r.id}: ${r.metrics.graded} graded on ${r.backend}` +
              (acc ? `, ${(acc.value * 100).toFixed(1)}% pass` : ""),
          )
          onStarted(r.id)
        },
        onError: (e) => toast.error(e.message),
      },
    )
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>New run</CardTitle>
        <CardDescription className="max-w-3xl">
          Every candidate runs in the sandbox. SQL runs against the visible warehouse and {"hidden"}{" "}
          variants that differ in rows, prices and dates; Python runs on the prompt&apos;s examples,
          hidden edge cases and seeded differential cases, compared with the reference outside the
          sandbox. The <em>pool</em> is every labelled candidate, so it checks the grader; a{" "}
          <em>profile</em> is a scripted answerer, the offline stand-in for a model; <em>live</em>{" "}
          sends each prompt to a model and needs an API key on the server.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-wrap items-end gap-3">
        <Field
          label="Source"
          value={source}
          onChange={setSource}
          width="w-56"
          options={[
            { value: "pool", label: "Labelled pool (checks the grader)" },
            ...overview.profiles.map((p) => ({
              value: `profile:${p.id}`,
              label: `Profile: ${p.id}`,
            })),
            { value: LIVE, label: "Live model…" },
          ]}
        />
        {source === LIVE && (
          <label className="space-y-1">
            <span className="block text-xs text-muted-foreground">Model id</span>
            <Input
              className="w-56"
              value={model}
              onChange={(e) => setModel(e.target.value)}
              placeholder="model id"
              aria-label="Model id"
            />
          </label>
        )}
        <Field
          label="Backend"
          value={backend}
          onChange={setBackend}
          options={[
            {
              value: "auto",
              label: `Best available${overview.default_backend ? ` (${overview.default_backend})` : ""}`,
            },
            ...available.map((b) => ({ value: b.name, label: b.name })),
          ]}
        />
        <Field
          label="Tasks"
          value={kinds}
          onChange={setKinds}
          width="w-36"
          options={[
            { value: "both", label: "SQL + Python" },
            { value: "sql", label: "SQL only" },
            { value: "python", label: "Python only" },
          ]}
        />
        <label className="space-y-1">
          <span className="block text-xs text-muted-foreground">Seed</span>
          <Input
            className="w-28"
            inputMode="numeric"
            value={seed}
            onChange={(e) => setSeed(e.target.value.replace(/[^0-9]/g, ""))}
            placeholder="default"
            aria-label="Seed"
          />
        </label>
        <Button
          onClick={launch}
          disabled={start.isPending || (source === LIVE && model.trim() === "")}
        >
          {start.isPending ? <Loader2 className="animate-spin" /> : <Play />}
          {start.isPending ? "Grading…" : "Grade"}
        </Button>
        {source.startsWith("profile:") && (
          <p className="basis-full text-xs text-muted-foreground">
            {overview.profiles.find((p) => `profile:${p.id}` === source)?.note}
          </p>
        )}
      </CardContent>
    </Card>
  )
}
