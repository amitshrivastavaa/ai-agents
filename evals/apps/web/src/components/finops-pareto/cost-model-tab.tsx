"use client"

import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { FpOverview } from "@/lib/api/client"

const num = (v: number) => (Number.isInteger(v) ? v.toLocaleString() : v.toFixed(2))

/** Where costs come from, how prompts are versioned and what the simulation assumes. */
export function CostModelTab({ overview }: { overview: FpOverview }) {
  const sim = overview.simulation
  const efforts = Object.keys(sim.effort_bonus)
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Price book</CardTitle>
          <CardDescription className="max-w-3xl">
            USD per million tokens: the single source of truth for every cost on this page. Each
            case is billed from its own token usage; each run&apos;s total is then recomputed from
            these prices and checked against the provider-reported and runner totals.
          </CardDescription>
        </CardHeader>
        <CardContent className="overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Model</TableHead>
                <TableHead className="text-right">Input</TableHead>
                <TableHead className="text-right">Output</TableHead>
                <TableHead className="text-right">Cache read</TableHead>
                <TableHead className="text-right">Cache write</TableHead>
                <TableHead>Offline</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {overview.prices.map((p) => (
                <TableRow key={p.model}>
                  <TableCell className="font-mono text-xs">{p.model}</TableCell>
                  <TableCell className="text-right tabular-nums">${p.input}</TableCell>
                  <TableCell className="text-right tabular-nums">${p.output}</TableCell>
                  <TableCell className="text-right tabular-nums">${p.cache_read}</TableCell>
                  <TableCell className="text-right tabular-nums">${p.cache_write}</TableCell>
                  <TableCell>
                    {p.simulated_behaviour ? (
                      <Badge variant="secondary">simulated behaviour</Badge>
                    ) : (
                      <span className="text-xs text-muted-foreground">live only</span>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Prompt variants</CardTitle>
          <CardDescription className="max-w-3xl">
            A config&apos;s version hashes its model, effort, max_tokens, prompt version and prompt
            text, so editing a prompt without bumping its version still yields a new config version.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {overview.prompts.map((p) => (
            <details key={p.id} className="rounded-lg border p-3">
              <summary className="cursor-pointer text-sm">
                <span className="font-medium">{p.id}</span>{" "}
                <span className="text-muted-foreground">
                  · {p.version} · text {p.text_hash} · {p.description}
                </span>
              </summary>
              <pre className="mt-2 rounded bg-muted p-3 text-xs whitespace-pre-wrap">
                {p.system}
              </pre>
            </details>
          ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Selection rule</CardTitle>
        </CardHeader>
        <CardContent className="max-w-3xl space-y-2 text-sm text-muted-foreground">
          <p>
            A config is eligible only when the <em>lower bound</em> of its accuracy interval
            (Wilson, on graded cases) is at or above the target. Among eligible configs the cheapest
            wins, on mean cost per task or on cost per correct task. A config whose observed
            accuracy clears the target but whose interval does not is reported as the naive pick,
            with the sample size at which its bound would clear the target if its accuracy held.
          </p>
          <p>
            Harness errors (transport failures, timeouts) are excluded from accuracy and cost.
            Refusals and unparseable answers are the agent&apos;s own failures: they count as wrong
            and are billed.
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            Simulation assumptions <Badge variant="secondary">{sim.version}</Badge>
          </CardTitle>
          <CardDescription className="max-w-3xl">
            Used only by the offline backend, and stored with every simulated sweep. These numbers
            are invented to demonstrate the method. They are not measurements of any model.
            P(correct) = sigmoid(skill + effort bonus + prompt bonus − difficulty − category + case
            effect), with draws correlated across configs (ρ = {sim.rho}); reasoning tokens scale
            with effort and difficulty; latency = time to first token + output ÷ throughput.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4 overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Model</TableHead>
                <TableHead className="text-right">Skill (logit)</TableHead>
                <TableHead className="text-right">Reasoning scale</TableHead>
                <TableHead className="text-right">TTFT ms</TableHead>
                <TableHead className="text-right">Tokens / s</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {Object.entries(sim.models).map(([m, b]) => (
                <TableRow key={m}>
                  <TableCell className="font-mono text-xs">{m}</TableCell>
                  <TableCell className="text-right tabular-nums">{num(b.skill)}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {num(b.reasoning_scale)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{num(b.ttft_ms)}</TableCell>
                  <TableCell className="text-right tabular-nums">{num(b.tokens_per_s)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Effort</TableHead>
                {efforts.map((e) => (
                  <TableHead key={e} className="text-right">
                    {e}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              <TableRow>
                <TableCell>Accuracy bonus (logit)</TableCell>
                {efforts.map((e) => (
                  <TableCell key={e} className="text-right tabular-nums">
                    {num(sim.effort_bonus[e])}
                  </TableCell>
                ))}
              </TableRow>
              <TableRow>
                <TableCell>Reasoning tokens (medium case)</TableCell>
                {efforts.map((e) => (
                  <TableCell key={e} className="text-right tabular-nums">
                    {num(sim.effort_reasoning_tokens[e])}
                  </TableCell>
                ))}
              </TableRow>
            </TableBody>
          </Table>
          <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
            {Object.entries(sim.prompt_bonus).map(([p, v]) => (
              <div key={p} className="flex justify-between gap-3">
                <dt className="text-muted-foreground">
                  prompt “{p}”: bonus · malformed-when-wrong
                </dt>
                <dd className="tabular-nums">
                  {num(v)} · {(sim.prompt_malformed_rate[p] * 100).toFixed(0)}%
                </dd>
              </div>
            ))}
            {Object.entries(sim.difficulty_offset).map(([d, v]) => (
              <div key={d} className="flex justify-between gap-3">
                <dt className="text-muted-foreground">difficulty “{d}”: offset · reasoning ×</dt>
                <dd className="tabular-nums">
                  {num(v)} · {num(sim.difficulty_reasoning_scale[d])}
                </dd>
              </div>
            ))}
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">
                case effect sd · refusal share of wrong answers
              </dt>
              <dd className="tabular-nums">
                {num(sim.case_effect_sd)} · {(sim.refusal_rate * 100).toFixed(0)}%
              </dd>
            </div>
          </dl>
        </CardContent>
      </Card>
    </div>
  )
}
