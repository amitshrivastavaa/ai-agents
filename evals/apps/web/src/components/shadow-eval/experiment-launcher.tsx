"use client"

import { Loader2, Play } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { Field } from "@/components/redteam-fuzzer/fields"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import type { ShExperimentRequest, ShOverview } from "@/lib/api/client"
import { useRunExperiment } from "@/lib/api/shadow-eval"

/** The API's defaults, sent explicitly so a request is reproducible from its body alone. */
export const DEFAULT_REQUEST: ShExperimentRequest = {
  name: "",
  candidate_version: "cand-v1.5",
  prod_version: "prod-v1.4",
  n_requests: 100_000,
  traffic_seed: 7,
  rate: 0.05,
  salt: "shadow-1",
  unit: "session",
  seed: 7,
  quality_alpha: 0.02,
  quality_margin: 0,
  latency_tolerance: 0.1,
  cost_tolerance: 0.1,
  judge: "rubric",
  judge_rate: 0.1,
  judge_budget_usd: 2,
  max_pairs: null,
  shadow_budget_usd: null,
  stop_on_critical: false,
}

const SIZES = [
  { value: "20000", label: "20,000 requests" },
  { value: "40000", label: "40,000 requests" },
  { value: "100000", label: "100,000 requests" },
  { value: "200000", label: "200,000 requests" },
]
const RATES = ["0.01", "0.05", "0.1", "0.25", "0.5", "1"].map((v) => ({
  value: v,
  label: `${Number(v) * 100}%`,
}))
const ALPHAS = ["0.01", "0.02", "0.05"].map((v) => ({ value: v, label: v }))
const JUDGES = [
  { value: "rubric", label: "Rubric (offline)" },
  { value: "llm", label: "LLM (needs API key)" },
  { value: "off", label: "Off" },
]

/** Pick a candidate and the traffic, then replay it with the candidate in shadow. */
export function ExperimentLauncher({
  overview,
  onStarted,
}: {
  overview: ShOverview
  onStarted: (id: string) => void
}) {
  const run = useRunExperiment()
  const candidates = overview.versions.filter((v) => v.id !== overview.prod_version)
  const [candidate, setCandidate] = useState(candidates[0]?.id ?? "cand-v1.5")
  const [n, setN] = useState("100000")
  const [rate, setRate] = useState("0.05")
  const [alpha, setAlpha] = useState("0.02")
  const [judge, setJudge] = useState<"rubric" | "llm" | "off">("rubric")
  const [stop, setStop] = useState(false)
  const chosen = overview.versions.find((v) => v.id === candidate)

  return (
    <Card>
      <CardHeader>
        <CardTitle>New shadow experiment</CardTitle>
        <CardDescription className="max-w-3xl">
          Replays synthetic production traffic. {overview.prod_version} answers every request; the
          chosen share of sessions is also sent to the candidate on a forked cart. A 100,000-request
          run takes about 20 seconds offline.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-end gap-3">
          <Field
            label="Candidate"
            value={candidate}
            onChange={setCandidate}
            width="w-56"
            options={candidates.map((v) => ({ value: v.id, label: v.id }))}
          />
          <Field label="Traffic" value={n} onChange={setN} options={SIZES} />
          <Field label="Shadow rate" value={rate} onChange={setRate} width="w-28" options={RATES} />
          <Field
            label="Task-success α"
            value={alpha}
            onChange={setAlpha}
            width="w-28"
            options={ALPHAS}
          />
          <Field
            label="Judge"
            value={judge}
            onChange={(v) => setJudge(v as typeof judge)}
            options={JUDGES}
          />
          <Field
            label="On a critical alert"
            value={stop ? "stop" : "continue"}
            onChange={(v) => setStop(v === "stop")}
            options={[
              { value: "continue", label: "Keep replaying" },
              { value: "stop", label: "Stop the experiment" },
            ]}
          />
          <Button
            onClick={() =>
              run.mutate(
                {
                  ...DEFAULT_REQUEST,
                  judge_rate: overview.judge_defaults.rate ?? DEFAULT_REQUEST.judge_rate,
                  judge_budget_usd:
                    overview.judge_defaults.budget_usd ?? DEFAULT_REQUEST.judge_budget_usd,
                  salt: overview.router_defaults.salt ?? DEFAULT_REQUEST.salt,
                  candidate_version: candidate,
                  prod_version: overview.prod_version,
                  n_requests: Number(n),
                  rate: Number(rate),
                  quality_alpha: Number(alpha),
                  judge,
                  stop_on_critical: stop,
                },
                {
                  onSuccess: (exp) => {
                    onStarted(exp.id)
                    toast.success(exp.verdict.headline)
                  },
                  onError: (e) => toast.error(e.message),
                },
              )
            }
            disabled={run.isPending}
          >
            {run.isPending ? <Loader2 className="animate-spin" /> : <Play />}
            {run.isPending ? "Replaying traffic…" : "Run experiment"}
          </Button>
        </div>
        {chosen && (
          <p className="text-xs text-muted-foreground">
            <span className="font-mono">{chosen.id}</span>: {chosen.description || chosen.label}
          </p>
        )}
        {judge === "llm" && !overview.live_available && (
          <p className="text-xs text-status-critical">
            No API key is configured: the LLM judge will be refused. Use the rubric judge.
          </p>
        )}
      </CardContent>
    </Card>
  )
}
