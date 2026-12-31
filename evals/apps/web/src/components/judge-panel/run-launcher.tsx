"use client"

import { Loader2, Play } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { Field } from "@/components/redteam-fuzzer/fields"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import type { JpOverview, JpRunRequest } from "@/lib/api/client"
import { useRunPanel } from "@/lib/api/judge-panel"
import { cn } from "@/lib/utils"

/** The API's defaults, sent explicitly so a request is reproducible from its body alone. */
export const DEFAULT_REQUEST: JpRunRequest = {
  name: "",
  judges: ["sim-alpha", "sim-beta", "sim-gamma"],
  n_base: 300,
  quality_pairs: 120,
  verbosity_probes: 80,
  annotators_per_item: 3,
  calibration_share: 0.5,
  labelset: null,
  budget_usd: null,
  exclude_self: "flagged",
  length_normalise: true,
  per_criterion_calibration: true,
  pairwise: true,
  spread_threshold: 1,
  length_guard: 0.2,
  seed: 7,
}

const SIZES = [
  { value: "100", label: "100 originals (≈170 replies)" },
  { value: "300", label: "300 originals (≈500 replies)" },
  { value: "600", label: "600 originals (≈1,000 replies)" },
]
const POLICIES = [
  { value: "flagged", label: "Only judges flagged" },
  { value: "always", label: "Every judge, always" },
  { value: "never", label: "Never" },
]
const SPREADS = ["0.5", "0.75", "1", "1.5"].map((v) => ({ value: v, label: v }))

const sizeFor = (n: number) => ({
  n_base: n,
  quality_pairs: Math.round(n * 0.4),
  verbosity_probes: Math.round(n * (80 / 300)),
})

export function RunLauncher({
  overview,
  onStarted,
}: {
  overview: JpOverview
  onStarted: (id: string) => void
}) {
  const run = useRunPanel()
  const [picked, setPicked] = useState<string[]>(DEFAULT_REQUEST.judges ?? [])
  const [size, setSize] = useState("300")
  const [policy, setPolicy] = useState<JpRunRequest["exclude_self"]>("flagged")
  const [spread, setSpread] = useState("1")
  const [budget, setBudget] = useState("5")
  const live = picked.some((id) => overview.judges.find((j) => j.judge.id === id && !j.simulated))
  const toggle = (id: string) =>
    setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]))

  return (
    <Card>
      <CardHeader>
        <CardTitle>New panel run</CardTitle>
        <CardDescription className="max-w-3xl">
          Every judge scores every reply on every criterion and judges every pair in both orders.
          Biases are measured and mitigated, each judge is calibrated on half the replies, and the
          panel is compared with the experts on the other half. The default offline run takes a few
          seconds.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <fieldset className="space-y-2">
          <legend className="text-xs text-muted-foreground">Judges</legend>
          <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">
            {overview.judges.map((o) => {
              const on = picked.includes(o.judge.id)
              return (
                <label
                  key={o.judge.id}
                  className={cn(
                    "flex cursor-pointer items-start gap-2 rounded-md border p-2.5 text-sm",
                    on && "border-foreground/40 bg-muted/50",
                    !o.available && "cursor-not-allowed opacity-60",
                  )}
                >
                  <input
                    type="checkbox"
                    className="mt-1"
                    checked={on}
                    disabled={!o.available}
                    onChange={() => toggle(o.judge.id)}
                  />
                  <span className="space-y-0.5">
                    <span className="block font-medium">{o.judge.label}</span>
                    <span className="block font-mono text-xs text-muted-foreground">
                      {o.judge.model}
                    </span>
                    <span className="block text-xs text-muted-foreground">
                      {o.simulated && o.planted
                        ? `planted: ${describePlanted(o.planted)}`
                        : o.available
                          ? `$${o.price_in_per_mtok} / $${o.price_out_per_mtok} per M tokens`
                          : o.reason}
                    </span>
                  </span>
                </label>
              )
            })}
          </div>
        </fieldset>
        <div className="flex flex-wrap items-end gap-3">
          <Field
            label="Reference set"
            value={size}
            onChange={setSize}
            width="w-60"
            options={SIZES}
          />
          <Field
            label="Exclude on own family"
            value={policy}
            onChange={(v) => setPolicy(v as JpRunRequest["exclude_self"])}
            width="w-52"
            options={POLICIES}
          />
          <Field
            label="Review if spread ≥"
            value={spread}
            onChange={setSpread}
            width="w-24"
            options={SPREADS}
          />
          {live && (
            <label className="space-y-1">
              <span className="block text-xs text-muted-foreground">Spend cap (USD)</span>
              <Input
                type="number"
                min={0.5}
                step={0.5}
                value={budget}
                onChange={(e) => setBudget(e.target.value)}
                className="w-28"
              />
            </label>
          )}
          <Button
            disabled={run.isPending || picked.length === 0}
            onClick={() =>
              run.mutate(
                {
                  ...DEFAULT_REQUEST,
                  ...sizeFor(Number(size)),
                  judges: picked,
                  exclude_self: policy,
                  spread_threshold: Number(spread),
                  budget_usd: live ? Number(budget) : null,
                },
                {
                  onSuccess: (r) => {
                    onStarted(r.id)
                    const ok = r.acceptance.panel_kappa_reaches_experts
                    toast[ok ? "success" : "warning"](
                      ok
                        ? "Panel reaches the experts' agreement"
                        : "Panel falls short of the experts",
                    )
                  },
                  onError: (e) => toast.error(e.message),
                },
              )
            }
          >
            {run.isPending ? <Loader2 className="animate-spin" /> : <Play />}
            {run.isPending ? "Judging…" : "Run panel"}
          </Button>
        </div>
        {live && (
          <p className="text-xs text-muted-foreground">
            Live judges are billed. Each call reserves its worst case against the cap before it is
            sent, so the run stops short of the cap rather than crossing it.
          </p>
        )}
      </CardContent>
    </Card>
  )
}

export function describePlanted(p: NonNullable<JpOverview["judges"][number]["planted"]>) {
  const parts: string[] = []
  if (p.position) parts.push(`first-slot bonus ${p.position}`)
  if (p.verbosity) parts.push(`length +${p.verbosity}/ln(words)`)
  if (p.self_preference) parts.push(`own family +${p.self_preference}`)
  if (p.leniency) parts.push(`${p.leniency > 0 ? "lenient" : "strict"} ${Math.abs(p.leniency)}`)
  parts.push(`noise ${p.noise}`)
  return parts.join(", ")
}
