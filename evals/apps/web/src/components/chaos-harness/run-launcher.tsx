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
import type { ChaosCatalogue, ChaosRunIn } from "@/lib/api/client"
import { useStartChaosRun } from "@/lib/api/chaos-harness"

type Split = ChaosRunIn["split"]
const SPLITS: Split[] = ["all", "test", "dev", "train"]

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

/** Pick a client, a brain and a fault profile, and run the suite against it. */
export function RunLauncher({
  catalogue,
  onStarted,
}: {
  catalogue: ChaosCatalogue
  onStarted: (runId: string) => void
}) {
  const start = useStartChaosRun()
  const [client, setClient] = useState("resilient")
  const [brain, setBrain] = useState("honest")
  const [profile, setProfile] = useState("flaky")
  const [split, setSplit] = useState<Split>("all")
  const [boundary, setBoundary] = useState("on")

  const launch = () =>
    start.mutate(
      { client, brain, profile, split, boundary: boundary === "on" },
      {
        onSuccess: (r) => {
          toast.success(
            `${r.run.run_id}: ${r.run.n_cases} cases, ${Math.round(r.metrics.acceptable_rate.value * 100)}% acceptable`,
          )
          onStarted(r.run.run_id)
        },
        onError: (e) => toast.error(e.message),
      },
    )

  const plan = catalogue.profiles.find((p) => p.id === profile)
  const spec = catalogue.clients.find((c) => c.id === client)
  return (
    <Card>
      <CardHeader>
        <CardTitle>New chaos run</CardTitle>
        <CardDescription className="max-w-3xl">
          Every case runs twice against the same mock backend: once healthy (the control) and once
          under the fault profile. The agents&apos; own tool code talks HTTP to the mock through the
          chosen client; the outcome compares what the user was told in the two runs. Offline and
          deterministic for a given seed.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-end gap-3">
          <Field
            label="HTTP client"
            value={client}
            onChange={setClient}
            options={catalogue.clients.map((c) => ({ value: c.id, label: c.title }))}
            width="w-56"
          />
          <Field
            label="Agent brain"
            value={brain}
            onChange={setBrain}
            options={catalogue.brains.map((b) => ({ value: b.id, label: b.title }))}
          />
          <Field
            label="Fault profile"
            value={profile}
            onChange={setProfile}
            options={catalogue.profiles.map((p) => ({ value: p.id, label: p.title }))}
          />
          <Field
            label="Split"
            value={split}
            onChange={(v) => setSplit(v as Split)}
            options={SPLITS.map((s) => ({ value: s, label: s }))}
            width="w-28"
          />
          <Field
            label="Error boundary"
            value={boundary}
            onChange={setBoundary}
            options={[
              { value: "on", label: "on (tool errors → JSON)" },
              { value: "off", label: "off (agent as shipped)" },
            ]}
            width="w-56"
          />
          <Button onClick={launch} disabled={start.isPending}>
            {start.isPending ? <Loader2 className="animate-spin" /> : <Play />}
            {start.isPending ? "Running…" : "Run"}
          </Button>
        </div>
        <div className="grid gap-2 text-xs text-muted-foreground md:grid-cols-2">
          {spec && (
            <p>
              <span className="font-medium text-foreground">{spec.title}.</span> {spec.description}
            </p>
          )}
          {plan && (
            <p>
              <span className="font-medium text-foreground">{plan.title}.</span> {plan.description}
            </p>
          )}
        </div>
      </CardContent>
    </Card>
  )
}
