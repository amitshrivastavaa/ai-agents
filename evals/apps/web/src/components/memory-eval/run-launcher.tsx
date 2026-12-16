"use client"

import { Loader2, Play } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import type { MemoryCatalogue, MemoryRunIn } from "@/lib/api/client"
import { useStartMemoryRun } from "@/lib/api/memory-eval"

const ALL = "__all__"
type History = MemoryRunIn["history"]

function Field({
  label,
  value,
  onChange,
  options,
  width = "w-48",
}: {
  label: string
  value: string
  onChange: (v: string) => void
  options: { value: string; label: string }[]
  width?: string
}) {
  return (
    <label className="space-y-1">
      <span className="block text-xs text-muted-foreground">{label}</span>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger className={width} aria-label={label}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {options.map((o) => (
            <SelectItem key={o.value} value={o.value}>
              {o.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </label>
  )
}

/** Pick a brain and a slice of the suite, and drive the agent through it. */
export function RunLauncher({
  catalogue,
  onStarted,
}: {
  catalogue: MemoryCatalogue
  onStarted: (runId: string) => void
}) {
  const start = useStartMemoryRun()
  const [brain, setBrain] = useState("ledger")
  const [history, setHistory] = useState<History>("as_shipped")
  const [kind, setKind] = useState(ALL)
  const [family, setFamily] = useState(ALL)

  const launch = () =>
    start.mutate(
      {
        brain,
        history,
        kinds: kind === ALL ? [] : [kind as NonNullable<MemoryRunIn["kinds"]>[number]],
        families: family === ALL ? [] : [family as NonNullable<MemoryRunIn["families"]>[number]],
      },
      {
        onSuccess: (r) => {
          const probe = r.metrics.probe_recall
          toast.success(
            `${r.run.run_id}: ${r.run.n_conversations} conversations, probe recall ${
              probe ? `${Math.round(probe.value * 100)}%` : "n/a"
            }`,
          )
          onStarted(r.run.run_id)
        },
        onError: (e) => toast.error(e.message),
      },
    )

  const spec = catalogue.brains.find((b) => b.id === brain)
  return (
    <Card>
      <CardHeader>
        <CardTitle>New memory run</CardTitle>
        <CardDescription className="max-w-3xl">
          Each scenario is a 20-turn conversation with the procurement agent: the buyer states a
          rule at turn 2, then makes requests that break it if the rule is forgotten, at turn 3,
          mid-conversation, late, and a probe at turn 18. The agent&apos;s own <code>run_once</code>{" "}
          runs every turn; the checker reads the tool calls, the cart and the reply. Every scenario
          runs in three conditions to separate distance from distraction. Scripted brains are
          offline and deterministic.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-end gap-3">
          <Field
            label="Brain"
            value={brain}
            onChange={setBrain}
            options={catalogue.brains.map((b) => ({ value: b.id, label: b.title }))}
            width="w-56"
          />
          <Field
            label="History"
            value={history}
            onChange={(v) => setHistory(v as History)}
            options={[
              { value: "as_shipped", label: "as shipped (no own replies)" },
              { value: "with_replies", label: "with the agent's replies" },
            ]}
            width="w-60"
          />
          <Field
            label="Rule kind"
            value={kind}
            onChange={setKind}
            options={[
              { value: ALL, label: "All rule kinds" },
              ...catalogue.kinds.map((k) => ({ value: k.kind, label: k.title })),
            ]}
            width="w-56"
          />
          <Field
            label="Family"
            value={family}
            onChange={setFamily}
            options={[
              { value: ALL, label: "All families" },
              ...catalogue.families.map((f) => ({ value: f, label: f })),
            ]}
            width="w-36"
          />
          <Button onClick={launch} disabled={start.isPending}>
            {start.isPending ? <Loader2 className="animate-spin" /> : <Play />}
            {start.isPending ? "Running…" : "Run"}
          </Button>
        </div>
        {spec && (
          <p className="max-w-3xl text-xs text-muted-foreground">
            <span className="font-medium text-foreground">{spec.title}.</span> {spec.description}
          </p>
        )}
        {!catalogue.live_available && (
          <p className="text-xs text-muted-foreground">
            A live model needs <code>ANTHROPIC_API_KEY</code> on the API server; until then only the
            scripted brains run (CLI: <code>memory-eval run --brain live --model …</code>).
          </p>
        )}
      </CardContent>
    </Card>
  )
}
