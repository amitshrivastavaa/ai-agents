"use client"

import { Loader2, Play } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { Field } from "@/components/redteam-fuzzer/fields"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { useMinerDatasets, useRunStudy } from "@/lib/api/disagreement-miner"

const LIVE = "live"

/** Choose a label set, a judge and a drafter, and run a study. */
export function StudyLauncher({ onStarted }: { onStarted: (id: string) => void }) {
  const datasets = useMinerDatasets()
  const run = useRunStudy()
  const [dataset, setDataset] = useState("synthetic")
  const [judge, setJudge] = useState("offline")
  const [judgeModel, setJudgeModel] = useState("")
  const [drafter, setDrafter] = useState("offline")
  const [drafterModel, setDrafterModel] = useState("")
  const [items, setItems] = useState("600")
  const [seed, setSeed] = useState("7")
  const [rounds, setRounds] = useState("4")

  const chosen = datasets.data?.find((d) => d.id === dataset)
  const canIngested = (chosen?.judge_labels ?? 0) > 0
  const launch = () => {
    const j = judge === LIVE ? `live:${judgeModel.trim()}` : judge
    const d = drafter === LIVE ? `live:${drafterModel.trim()}` : drafter
    run.mutate(
      {
        dataset,
        items: Number(items) || 600,
        per_item: 3,
        seed: Number(seed) || 0,
        judge: j,
        drafter: d,
        rounds: Number(rounds),
      },
      {
        onSuccess: (s) => {
          const accepted = s.rounds.reduce((n, r) => n + r.adopted.length, 0)
          toast.success(
            `${s.id}: ${accepted} revision${accepted === 1 ? "" : "s"} adopted, rubric ${
              s.rubrics[s.rubrics.length - 1]?.version
            }`,
          )
          onStarted(s.id)
        },
        onError: (e) => toast.error(e.message),
      },
    )
  }
  const liveMissing =
    (judge === LIVE && !judgeModel.trim()) || (drafter === LIVE && !drafterModel.trim())

  return (
    <Card>
      <CardHeader>
        <CardTitle>New study</CardTitle>
        <CardDescription className="max-w-3xl">
          Items are split once by a seeded hash: half for <em>mining</em> (clusters are found and
          rules fitted there), a quarter for <em>validation</em> (every proposed revision must raise
          κ there with a 95% interval above zero, and fix more cells than it breaks), and a quarter
          for <em>test</em>, used once at the end to compare v1 with the final rubric. The offline
          judge applies the rubric&apos;s rules to features read from each reply; a live judge sends
          the exact prompt shown in the explorer and needs an API key on the server.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-wrap items-end gap-3">
        <Field
          label="Label set"
          value={dataset}
          onChange={(v) => {
            setDataset(v)
            if (judge === "ingested") setJudge("offline")
          }}
          width="w-72"
          options={[
            { value: "synthetic", label: "New synthetic set (simulated panel)" },
            ...(datasets.data ?? []).map((d) => ({
              value: d.id,
              label: `${d.name} · ${d.items} items`,
            })),
          ]}
        />
        {dataset === "synthetic" && (
          <label className="space-y-1">
            <span className="block text-xs text-muted-foreground">Items</span>
            <Input
              className="w-24"
              inputMode="numeric"
              value={items}
              onChange={(e) => setItems(e.target.value)}
              aria-label="Items"
            />
          </label>
        )}
        <Field
          label="Judge"
          value={judge}
          onChange={setJudge}
          width="w-56"
          options={[
            { value: "offline", label: "Offline rubric executor" },
            ...(canIngested ? [{ value: "ingested", label: "The set's own judge labels" }] : []),
            { value: LIVE, label: "Live model…" },
          ]}
        />
        {judge === LIVE && (
          <label className="space-y-1">
            <span className="block text-xs text-muted-foreground">Judge model</span>
            <Input
              className="w-48"
              value={judgeModel}
              onChange={(e) => setJudgeModel(e.target.value)}
              placeholder="model id"
              aria-label="Judge model"
            />
          </label>
        )}
        <Field
          label="Drafter"
          value={drafter}
          onChange={setDrafter}
          width="w-48"
          options={[
            { value: "offline", label: "Offline rule search" },
            { value: LIVE, label: "Live model…" },
          ]}
        />
        {drafter === LIVE && (
          <label className="space-y-1">
            <span className="block text-xs text-muted-foreground">Drafter model</span>
            <Input
              className="w-48"
              value={drafterModel}
              onChange={(e) => setDrafterModel(e.target.value)}
              placeholder="model id"
              aria-label="Drafter model"
            />
          </label>
        )}
        <Field
          label="Max rounds"
          value={rounds}
          onChange={setRounds}
          width="w-24"
          options={["0", "1", "2", "3", "4", "6", "8"].map((v) => ({ value: v, label: v }))}
        />
        <label className="space-y-1">
          <span className="block text-xs text-muted-foreground">Seed</span>
          <Input
            className="w-20"
            inputMode="numeric"
            value={seed}
            onChange={(e) => setSeed(e.target.value)}
            aria-label="Seed"
          />
        </label>
        <Button onClick={launch} disabled={run.isPending || liveMissing}>
          {run.isPending ? <Loader2 className="animate-spin" /> : <Play />}
          {run.isPending ? "Running…" : "Run study"}
        </Button>
      </CardContent>
    </Card>
  )
}
