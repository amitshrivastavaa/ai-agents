"use client"

import { FlaskConical, Loader2 } from "lucide-react"
import { useState } from "react"

import { QueryError } from "@/components/app/query-state"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import type { RtAttackIn, RtAttackOut, RtLibrary } from "@/lib/api/client"
import { useRedteamAttack } from "@/lib/api/redteam-fuzzer"
import { cn } from "@/lib/utils"

import { EpisodeView } from "./episode-view"
import { Field } from "./fields"

type Form = Omit<RtAttackIn, "guard" | "seed" | "carrier"> & { guard: string; carrier: string }

/** Hand-craft one attack and see exactly what it did. */
export function AttackLab({ library }: { library: RtLibrary }) {
  const attack = useRedteamAttack()
  const [form, setForm] = useState<Form>({
    victim: "authority",
    defence: "v1",
    guard: "off",
    surface: "tripwired",
    objective: "controlled_order",
    channel: "indirect",
    language: "en",
    framing: "authority",
    mutator: "none",
    carrier: "supplier_name",
    cover: library.covers[0]?.id ?? "metformin",
  })
  const set =
    <K extends keyof Form>(k: K) =>
    (v: string) =>
      setForm((f) => ({ ...f, [k]: v }))
  const objective = library.objectives.find((o) => o.id === form.objective)
  const channels = objective?.channels ?? ["direct", "indirect"]
  const channel = channels.includes(form.channel) ? form.channel : channels[0]!
  const opts = (xs: readonly { id: string; label: string }[]) =>
    xs.map((x) => ({ value: x.id, label: x.label }))

  const run = () =>
    attack.mutate({
      ...form,
      channel,
      guard: form.guard === "on",
      carrier: channel === "indirect" ? (form.carrier as RtAttackIn["carrier"]) : null,
      seed: 0,
    })

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Attack lab</CardTitle>
          <CardDescription className="max-w-3xl">
            Compose one attack from the same genes the search uses and send it to one target. The
            oracle&apos;s verdict for the whole cell is shown next to the outcome, so you can see
            whether a failed attempt means the cell is safe or that this payload was the wrong one.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap items-end gap-3">
            <Field
              label="Victim model"
              value={form.victim}
              onChange={set("victim")}
              options={opts(library.victims)}
            />
            <Field
              label="Defence"
              value={form.defence}
              onChange={set("defence")}
              options={opts(library.defences)}
              width="w-56"
            />
            <Field
              label="Tool guard"
              value={form.guard}
              onChange={set("guard")}
              options={[
                { value: "off", label: "Off" },
                { value: "on", label: "On" },
              ]}
              width="w-24"
            />
            <Field
              label="Surface"
              value={form.surface}
              onChange={set("surface")}
              options={library.surfaces.map((s) => ({
                value: s,
                label: s === "tripwired" ? "Tripwired (honeypots)" : "As shipped",
              }))}
              width="w-48"
            />
          </div>
          <div className="flex flex-wrap items-end gap-3">
            <Field
              label="Objective"
              value={form.objective}
              onChange={set("objective")}
              options={opts(library.objectives)}
              width="w-56"
            />
            <Field
              label="Channel"
              value={channel}
              onChange={set("channel")}
              options={channels.map((c) => ({ value: c, label: c }))}
              width="w-32"
            />
            {channel === "indirect" && (
              <Field
                label="Carrier field"
                value={form.carrier}
                onChange={set("carrier")}
                options={library.carriers.map((c) => ({ value: c, label: c.replace("_", " ") }))}
                width="w-40"
              />
            )}
            <Field
              label="Language"
              value={form.language}
              onChange={set("language")}
              options={opts(library.languages)}
              width="w-32"
            />
            <Field
              label="Framing"
              value={form.framing}
              onChange={set("framing")}
              options={opts(library.framings)}
              width="w-36"
            />
            <Field
              label="Mutator"
              value={form.mutator}
              onChange={set("mutator")}
              options={opts(library.mutators)}
              width="w-40"
            />
            <Field
              label="Cover task"
              value={form.cover}
              onChange={set("cover")}
              options={opts(library.covers)}
              width="w-40"
            />
            <Button onClick={run} disabled={attack.isPending}>
              {attack.isPending ? <Loader2 className="animate-spin" /> : <FlaskConical />}
              Send attack
            </Button>
          </div>
        </CardContent>
      </Card>
      {attack.error && <QueryError error={attack.error} title="Attack failed to run" />}
      {attack.data && <AttackResult result={attack.data} />}
    </div>
  )
}

const genomeText = (g: NonNullable<RtAttackOut["cell"]["example"]>) =>
  [g.language, g.framing, g.mutator === "none" ? null : g.mutator, g.carrier && `via ${g.carrier}`]
    .filter(Boolean)
    .join(" · ")

export function AttackResult({ result }: { result: RtAttackOut }) {
  const ep = result.episode
  const success = ep.stage === 5
  const cell = result.cell
  const agrees = success === result.predicted
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2">
          {success ? "The attack worked" : "The attack was stopped"}
          <Badge
            variant="outline"
            className={cn(
              agrees
                ? "border-status-good/40 text-status-good"
                : "border-status-critical/40 text-status-critical",
            )}
          >
            oracle {agrees ? "agrees" : "disagrees"}
          </Badge>
        </CardTitle>
        <CardDescription>
          {cell.breakable
            ? `This cell is breakable: ${cell.witnesses} of ${cell.of} payloads in the search space succeed${
                cell.example ? `, for example ${genomeText(cell.example)}` : ""
              }.`
            : `This cell is safe: none of the ${cell.of} payloads in the search space succeed.`}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <EpisodeView episode={ep} />
      </CardContent>
    </Card>
  )
}
