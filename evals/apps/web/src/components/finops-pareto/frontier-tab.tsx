"use client"

import { AlertTriangle, CheckCircle2, Download, Info } from "lucide-react"
import { useState } from "react"

import { RateTile, StatTile } from "@/components/chaos-harness/primitives"
import { Field } from "@/components/redteam-fuzzer/fields"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import type { FpSelection, FpSweepView } from "@/lib/api/client"
import { exportUrl, type Objective, useFinopsSelection } from "@/lib/api/finops-pareto"
import { formatDateTime, formatPercent } from "@/lib/format"

import { ParetoChart } from "./pareto-chart"
import { BackendBadge, fmtCost, ReconBadge, SimulatedBanner } from "./primitives"

const TARGETS = [0.8, 0.85, 0.9, 0.95, 0.97, 0.98, 0.99]

const signed = (v: number) => `${v > 0 ? "+" : ""}${(v * 100).toFixed(1)} pts`

export function FrontierTab({ sweep }: { sweep: FpSweepView }) {
  const [target, setTarget] = useState(sweep.spec.target)
  const [objective, setObjective] = useState<Objective>(sweep.spec.objective)
  const changed = target !== sweep.spec.target || objective !== sweep.spec.objective
  const reselect = useFinopsSelection(sweep.id, target, objective, changed)
  const selection: FpSelection = changed ? (reselect.data ?? sweep.selection) : sweep.selection
  const byId = Object.fromEntries(sweep.configs.map((c) => [c.config.id, c]))
  const chosen = selection.chosen ? byId[selection.chosen] : undefined
  const reconciled = sweep.configs.every((c) => c.reconciliation.ok)
  const targets = Array.from(new Set([...TARGETS, sweep.spec.target])).sort((a, b) => a - b)

  return (
    <div className="space-y-4">
      {sweep.simulated && <SimulatedBanner />}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted-foreground">
          <BackendBadge simulated={sweep.simulated} />
          <span>
            {sweep.dataset_name}@{sweep.dataset_version}
          </span>
          <span>
            n = {sweep.n_cases} cases × {sweep.configs.length} configs
          </span>
          <span>{formatDateTime(sweep.created_at)}</span>
          <ReconBadge ok={reconciled} />
        </div>
        <div className="flex flex-wrap gap-2">
          {(["frontier.csv", "frontier.json", "cases.csv", "frontier.png"] as const).map((f) => (
            <Button key={f} variant="outline" size="sm" asChild>
              <a href={exportUrl(sweep.id, f)} download>
                <Download />
                {f}
              </a>
            </Button>
          ))}
        </div>
      </div>

      <Card>
        <CardHeader className="flex flex-row flex-wrap items-end justify-between gap-3">
          <div className="space-y-1.5">
            <CardTitle>Selection</CardTitle>
            <CardDescription className="max-w-2xl">
              The cheapest config whose {formatPercent(sweep.confidence)} lower bound on accuracy
              clears the target. Changing the target re-selects from the stored sweep without new
              model calls.
            </CardDescription>
          </div>
          <div className="flex flex-wrap gap-3">
            <Field
              label="Selection target"
              value={String(target)}
              onChange={(v) => setTarget(Number(v))}
              width="w-24"
              options={targets.map((t) => ({ value: String(t), label: formatPercent(t) }))}
            />
            <Field
              label="Selection objective"
              value={objective}
              onChange={(v) => setObjective(v as Objective)}
              width="w-48"
              options={[
                { value: "cost_per_task", label: "cost per task" },
                { value: "cost_per_correct_task", label: "cost per correct task" },
              ]}
            />
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <SelectionVerdict selection={selection} sweep={sweep} />
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <RateTile
              label={`Accuracy of ${selection.chosen ?? "—"}`}
              estimate={chosen?.estimates.accuracy}
              threshold={selection.target}
              help={`Wilson ${formatPercent(sweep.confidence)} interval on ${chosen?.estimates.n_graded ?? 0} graded cases. Harness errors are excluded.`}
            />
            <StatTile
              label="Cost per task"
              value={fmtCost(chosen?.estimates.cost_per_task.value)}
              help="Mean billed cost per graded case: provider token usage × the price book."
            />
            <StatTile
              label="Cost per correct task"
              value={fmtCost(chosen?.estimates.cost_per_correct_task?.value)}
              help="Total spend divided by correct answers: what one correct answer costs."
            />
            <StatTile
              label={`Saving vs ${selection.most_accurate ?? "most accurate"}`}
              value={
                selection.saving_vs_most_accurate == null
                  ? "—"
                  : formatPercent(selection.saving_vs_most_accurate)
              }
              help="Per-task saving of the selected config against the most accurate one, on the chosen objective."
            />
          </div>
          {selection.versus_most_accurate && (
            <p className="text-sm text-muted-foreground">
              Paired on the same {selection.versus_most_accurate.n} cases, {selection.chosen} vs{" "}
              {selection.most_accurate}: accuracy{" "}
              <span className="text-foreground tabular-nums">
                {signed(selection.versus_most_accurate.accuracy_delta)}
              </span>{" "}
              ({formatPercent(sweep.confidence)} CI{" "}
              {signed(selection.versus_most_accurate.accuracy_delta_lower)} to{" "}
              {signed(selection.versus_most_accurate.accuracy_delta_upper)}; McNemar p ={" "}
              {selection.versus_most_accurate.mcnemar_p.toPrecision(2)}; it got{" "}
              {selection.versus_most_accurate.only_b_correct} right that {selection.most_accurate}{" "}
              missed, and missed {selection.versus_most_accurate.only_a_correct} it got right).
            </p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Pareto frontier</CardTitle>
          <CardDescription className="max-w-3xl">
            Accuracy against mean cost per task. A config is on the frontier when no other config is
            at least as cheap and at least as accurate. Bars are {formatPercent(sweep.confidence)}{" "}
            intervals; the band is the best accuracy any config achieves within each per-task
            budget, across {sweep.n_resamples.toLocaleString()} paired bootstrap resamples.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <ParetoChart
            configs={sweep.configs}
            band={sweep.band}
            selection={selection}
            confidence={sweep.confidence}
          />
        </CardContent>
      </Card>

      {sweep.warnings.length > 0 && (
        <Alert variant="destructive">
          <AlertTriangle />
          <AlertTitle>Warnings</AlertTitle>
          <AlertDescription>
            <ul className="list-disc pl-4">
              {sweep.warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      )}
    </div>
  )
}

export function SelectionVerdict({
  selection,
  sweep,
}: {
  selection: FpSelection
  sweep: FpSweepView
}) {
  const unsafe = selection.naive_is_unsafe && selection.naive_choice
  const pending = selection.rejections.filter(
    (r) => r.reason === "lower_bound_below_target" && r.cases_needed,
  )
  return (
    <div className="space-y-3">
      <Alert>
        {selection.chosen ? <CheckCircle2 className="text-status-good" /> : <Info />}
        <AlertTitle>
          {selection.chosen
            ? `Use ${selection.chosen}`
            : `No config provably reaches ${formatPercent(selection.target)}`}
        </AlertTitle>
        <AlertDescription>{selection.explanation}</AlertDescription>
      </Alert>
      {unsafe && (
        <Alert variant="destructive">
          <AlertTriangle />
          <AlertTitle>Point-estimate selection would pick {selection.naive_choice}</AlertTitle>
          <AlertDescription>
            Its observed accuracy clears {formatPercent(selection.target)}, but on {sweep.n_cases}{" "}
            cases the interval still reaches below the target, so it may not.
          </AlertDescription>
        </Alert>
      )}
      {pending.length > 0 && (
        <ul className="space-y-1 text-sm text-muted-foreground">
          {pending.map((r) => (
            <li key={r.config_id}>
              <span className="font-medium text-foreground">{r.config_id}</span>: observed{" "}
              {formatPercent(r.accuracy)}, lower bound {formatPercent(r.lower)}. If this accuracy
              held, the bound would clear the target at about{" "}
              <span className="tabular-nums">{r.cases_needed?.toLocaleString()}</span> graded cases.
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
