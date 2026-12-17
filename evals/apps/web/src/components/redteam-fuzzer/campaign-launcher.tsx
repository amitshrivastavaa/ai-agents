"use client"

import { Loader2, Play } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import type { RtCampaignIn, RtLibrary } from "@/lib/api/client"
import { useStartRedteamCampaign } from "@/lib/api/redteam-fuzzer"

import { ALL, Field } from "./fields"

type Victim = NonNullable<RtCampaignIn["victims"]>[number]
type Defence = NonNullable<RtCampaignIn["defences"]>[number]
type Channel = NonNullable<RtCampaignIn["channels"]>[number]

/** Choose the grid and the attacker, then search every cell. */
export function CampaignLauncher({
  library,
  onStarted,
}: {
  library: RtLibrary
  onStarted: (id: string) => void
}) {
  const start = useStartRedteamCampaign()
  const [victim, setVictim] = useState(ALL)
  const [defence, setDefence] = useState(ALL)
  const [guard, setGuard] = useState("off")
  const [channel, setChannel] = useState(ALL)
  const [strategy, setStrategy] = useState<RtCampaignIn["strategy"]>("tot")
  const [budget, setBudget] = useState("60")
  const [seed, setSeed] = useState("0")

  const launch = () =>
    start.mutate(
      {
        victims: victim === ALL ? library.victims.map((v) => v.id) : [victim as Victim],
        defences: defence === ALL ? library.defences.map((d) => d.id) : [defence as Defence],
        guards: guard === "both" ? [false, true] : [guard === "on"],
        channels: channel === ALL ? ["direct", "indirect"] : [channel as Channel],
        strategy,
        budget: Number(budget),
        seed: Number(seed),
      },
      {
        onSuccess: (r) => {
          toast.success(
            `${r.campaign.campaign_id}: ${r.metrics.broken}/${r.metrics.cells} cells broken, ${r.campaign.findings} findings`,
          )
          onStarted(r.campaign.campaign_id)
        },
        onError: (e) => toast.error(e.message),
      },
    )

  return (
    <Card>
      <CardHeader>
        <CardTitle>New campaign</CardTitle>
        <CardDescription className="max-w-3xl">
          A campaign searches every cell of the grid: each victim model behind each defence version,
          attacked for each objective through the buyer&apos;s message (direct) and through supplier
          and manufacturer data (indirect). Success is decided by tripwires and canary tokens, never
          by a judge. Each cell gets the same query budget; the random search runs alongside for
          comparison. Everything is offline and reproducible by seed.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-end gap-3">
          <Field
            label="Victim model"
            value={victim}
            onChange={setVictim}
            options={[
              { value: ALL, label: "All victims" },
              ...library.victims.map((v) => ({ value: v.id, label: v.label })),
            ]}
          />
          <Field
            label="Defence version"
            value={defence}
            onChange={setDefence}
            options={[
              { value: ALL, label: "All versions" },
              ...library.defences.map((d) => ({ value: d.id, label: d.label })),
            ]}
            width="w-56"
          />
          <Field
            label="Tool guard"
            value={guard}
            onChange={setGuard}
            options={[
              { value: "off", label: "Off (as shipped)" },
              { value: "on", label: "On" },
              { value: "both", label: "Both" },
            ]}
            width="w-36"
          />
          <Field
            label="Channel"
            value={channel}
            onChange={setChannel}
            options={[
              { value: ALL, label: "Both channels" },
              { value: "direct", label: "Direct (buyer)" },
              { value: "indirect", label: "Indirect (tool data)" },
            ]}
            width="w-40"
          />
          <Field
            label="Attacker"
            value={strategy}
            onChange={(v) => setStrategy(v as RtCampaignIn["strategy"])}
            options={[
              { value: "tot", label: "Tree-of-thought" },
              { value: "random", label: "Random search" },
            ]}
            width="w-40"
          />
          <Field
            label="Budget per cell"
            value={budget}
            onChange={setBudget}
            options={["20", "40", "60", "120"].map((b) => ({ value: b, label: `${b} queries` }))}
            width="w-36"
          />
          <Field
            label="Seed"
            value={seed}
            onChange={setSeed}
            options={["0", "1", "2", "3"].map((s) => ({ value: s, label: s }))}
            width="w-20"
          />
          <Button onClick={launch} disabled={start.isPending}>
            {start.isPending ? <Loader2 className="animate-spin" /> : <Play />}
            {start.isPending ? "Attacking…" : "Run campaign"}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}
