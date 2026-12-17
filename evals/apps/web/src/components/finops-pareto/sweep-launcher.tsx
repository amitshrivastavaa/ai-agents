"use client"

import { Loader2, Play } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { Field } from "@/components/redteam-fuzzer/fields"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import type { FpOverview, FpSweepConfig } from "@/lib/api/client"
import { type Objective, useRunSweep } from "@/lib/api/finops-pareto"

const SIZES = ["100", "200", "300", "380"]
const TARGETS = ["0.9", "0.95", "0.97", "0.99"]

/** Parse a pasted JSON list of configs; returns an error message instead of throwing. */
export function parseConfigs(text: string): FpSweepConfig[] | string {
  if (!text.trim()) return "paste a JSON list of configs"
  let raw: unknown
  try {
    raw = JSON.parse(text)
  } catch (e) {
    return `not valid JSON: ${(e as Error).message}`
  }
  if (!Array.isArray(raw) || raw.length === 0) return "expected a non-empty JSON list"
  for (const [i, c] of raw.entries()) {
    if (typeof c !== "object" || c === null) return `item ${i + 1} is not an object`
    for (const k of ["id", "label", "model", "prompt"]) {
      if (typeof (c as Record<string, unknown>)[k] !== "string")
        return `item ${i + 1}: "${k}" is required`
    }
  }
  return raw as FpSweepConfig[]
}

/** Choose the sample, target and backend, and run every config on the same cases. */
export function SweepLauncher({
  overview,
  onStarted,
}: {
  overview: FpOverview
  onStarted: (id: string) => void
}) {
  const run = useRunSweep()
  const [n, setN] = useState("300")
  const [seed, setSeed] = useState("7")
  const [target, setTarget] = useState("0.95")
  const [objective, setObjective] = useState<Objective>("cost_per_task")
  const [backend, setBackend] = useState<"simulated" | "live">("simulated")
  const [maxCost, setMaxCost] = useState("5")
  const [custom, setCustom] = useState(false)
  const [configText, setConfigText] = useState(() =>
    JSON.stringify(
      overview.default_configs.map((c) => c.config),
      null,
      2,
    ),
  )
  const parsed = custom ? parseConfigs(configText) : null
  const configError = typeof parsed === "string" ? parsed : null
  const liveBlocked = backend === "live" && (!overview.live_available || !(Number(maxCost) > 0))

  const launch = () => {
    run.mutate(
      {
        n_cases: Number(n),
        seed: Number(seed) || 0,
        target: Number(target),
        objective,
        backend,
        max_cost_usd: backend === "live" ? Number(maxCost) : null,
        configs: custom && Array.isArray(parsed) ? parsed : null,
        splits: ["dev", "test"],
        confidence: 0.95,
        n_resamples: 2000,
      },
      {
        onSuccess: (s) => {
          toast.success(
            s.selection.chosen
              ? `${s.id}: ${s.selection.chosen} selected at ${Number(target) * 100}%`
              : `${s.id}: no config's lower bound reaches the target`,
          )
          onStarted(s.id)
        },
        onError: (e) => toast.error(e.message),
      },
    )
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Run a sweep</CardTitle>
        <CardDescription className="max-w-3xl">
          Every config answers the same stratified sample of the golden dataset (dev and test
          splits; the holdout is kept for scoring the final choice). Each case is graded and billed
          from its own token usage, and every run&apos;s bill is reconciled against the price book.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-end gap-3">
          <Field
            label="Cases"
            value={n}
            onChange={setN}
            width="w-28"
            options={SIZES.map((s) => ({ value: s, label: s }))}
          />
          <label className="space-y-1">
            <span className="block text-xs text-muted-foreground">Seed</span>
            <Input
              className="w-24"
              inputMode="numeric"
              value={seed}
              onChange={(e) => setSeed(e.target.value.replace(/\D/g, ""))}
              aria-label="Seed"
            />
          </label>
          <Field
            label="Accuracy target"
            value={target}
            onChange={setTarget}
            width="w-28"
            options={TARGETS.map((t) => ({ value: t, label: `${Number(t) * 100}%` }))}
          />
          <Field
            label="Minimise"
            value={objective}
            onChange={(v) => setObjective(v as Objective)}
            width="w-48"
            options={[
              { value: "cost_per_task", label: "cost per task" },
              { value: "cost_per_correct_task", label: "cost per correct task" },
            ]}
          />
          <Field
            label="Backend"
            value={backend}
            onChange={(v) => setBackend(v as "simulated" | "live")}
            width="w-44"
            options={[
              { value: "simulated", label: "simulated (offline)" },
              {
                value: "live",
                label: overview.live_available ? "live (API)" : "live: needs a key",
              },
            ]}
          />
          {backend === "live" && (
            <label className="space-y-1">
              <span className="block text-xs text-muted-foreground">Spend cap (USD)</span>
              <Input
                className="w-28"
                inputMode="decimal"
                value={maxCost}
                onChange={(e) => setMaxCost(e.target.value.replace(/[^\d.]/g, ""))}
                aria-label="Spend cap in USD"
              />
            </label>
          )}
          <Button onClick={launch} disabled={run.isPending || liveBlocked || !!configError}>
            {run.isPending ? <Loader2 className="animate-spin" /> : <Play />}
            {run.isPending ? "Running…" : "Run sweep"}
          </Button>
        </div>
        {backend === "live" && !overview.live_available && (
          <p className="text-sm text-muted-foreground">
            Live sweeps call the provider and need <code>EVALKIT_ANTHROPIC_API_KEY</code> on the API
            server. Until then, use the simulated backend.
          </p>
        )}
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className="text-muted-foreground">Configs:</span>
            {!custom &&
              overview.default_configs.map((c) => (
                <Badge key={c.config.id} variant="outline" title={`${c.spec} · ${c.version}`}>
                  {c.config.id}
                </Badge>
              ))}
            <Button
              variant="link"
              size="sm"
              className="h-auto p-0"
              onClick={() => setCustom((v) => !v)}
              aria-expanded={custom}
            >
              {custom ? "use the default five" : "edit configs"}
            </Button>
          </div>
          {custom && (
            <div className="space-y-1">
              <Textarea
                value={configText}
                onChange={(e) => setConfigText(e.target.value)}
                rows={10}
                className="font-mono text-xs"
                aria-label="Configs as JSON"
                spellCheck={false}
              />
              <p
                className={
                  configError ? "text-sm text-status-critical" : "text-xs text-muted-foreground"
                }
              >
                {configError ??
                  "Each config: id, label, model (must be in the price book), prompt (standard, lean or checklist), effort (low…max or null), max_tokens."}
              </p>
            </div>
          )}
        </div>
      </CardContent>
    </Card>
  )
}
