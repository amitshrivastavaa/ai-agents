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
import type { ChaosCatalogue, ChaosClient, FaultPlan } from "@/lib/api/client"

import { SeverityBadge } from "./primitives"

type Rule = NonNullable<FaultPlan["rules"]>[number]

/** One line of plain English per fault rule. */
export function describeRule(rule: Rule): string {
  const where = rule.endpoints?.join(", ") ?? "*"
  switch (rule.type) {
    case "transient": {
      const mix = Object.entries(rule.mix)
        .map(([k, w]) => `${k} ${w}`)
        .join(", ")
      return `${Math.round(rule.rate * 100)}% of requests to ${where} fail (${mix}), at most ${rule.max_consecutive ?? 2} in a row`
    }
    case "window": {
      const start = rule.start_s ?? 0
      return `${rule.fault ?? "http_429"} on ${where} from ${start}s to ${start + rule.duration_s}s${rule.retry_after === false ? "" : " with Retry-After"}`
    }
    case "persistent":
      return `${rule.fault} on every request to ${where}${rule.retry_after_s ? ` (Retry-After ${rule.retry_after_s}s)` : ""}`
    default:
      return JSON.stringify(rule)
  }
}

/** The policy fields where a client departs from the reference client. */
export function policyDiff(client: ChaosClient, reference: ChaosClient | undefined): string[] {
  if (!reference) return []
  const a = client.policy as Record<string, unknown>
  const b = reference.policy as Record<string, unknown>
  return Object.keys(a)
    .filter((k) => JSON.stringify(a[k]) !== JSON.stringify(b[k]))
    .map((k) => `${k}=${JSON.stringify(a[k])}`)
}

export function CatalogueTab({ catalogue }: { catalogue: ChaosCatalogue }) {
  const reference = catalogue.clients.find((c) => c.reference)
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>HTTP clients</CardTitle>
          <CardDescription>
            Each client is the reference resilience policy with one or more deliberate defects. The
            labels are what the self-test expects the probes to find.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Client</TableHead>
                <TableHead>Differs from reference</TableHead>
                <TableHead>Labelled defects</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {catalogue.clients.map((c) => (
                <TableRow key={c.id}>
                  <TableCell className="max-w-md whitespace-normal">
                    <div className="flex items-center gap-2 font-medium">
                      {c.title}
                      {c.reference && <Badge variant="secondary">reference</Badge>}
                    </div>
                    <div className="text-xs text-muted-foreground">{c.description}</div>
                  </TableCell>
                  <TableCell className="font-mono text-[11px] whitespace-normal">
                    {c.reference ? (
                      <PolicySummary client={c} />
                    ) : (
                      policyDiff(c, reference).join(" ") || "—"
                    )}
                  </TableCell>
                  <TableCell>
                    <div className="flex flex-wrap gap-1">
                      {c.defects.map((d) => (
                        <Badge key={d} variant="outline" className="font-mono text-[11px]">
                          {d}
                        </Badge>
                      ))}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Fault profiles</CardTitle>
            <CardDescription>
              Rules are evaluated in order per request; draws are seeded per case.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {catalogue.profiles.map((p) => (
              <div key={p.id} className="space-y-1 border-b pb-3 last:border-0">
                <div className="flex items-center gap-2">
                  <span className="font-medium">{p.title}</span>
                  <span className="font-mono text-xs text-muted-foreground">{p.id}</span>
                </div>
                <p className="text-xs text-muted-foreground">{p.description}</p>
                <ul className="list-disc pl-5 font-mono text-[11px]">
                  {(p.rules ?? []).map((r, i) => (
                    <li key={i}>{describeRule(r)}</li>
                  ))}
                </ul>
              </div>
            ))}
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Fault kinds</CardTitle>
            <CardDescription>
              What the mock does, and what a good client does about it.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Fault</TableHead>
                  <TableHead>Expected client behaviour</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {catalogue.faults.map((f) => (
                  <TableRow key={f.kind}>
                    <TableCell className="align-top">
                      <div className="font-mono text-xs">{f.kind}</div>
                      <div className="text-[11px] text-muted-foreground">
                        {f.transient ? "transient" : "persistent"}
                        {f.status != null && ` · HTTP ${f.status}`}
                      </div>
                    </TableCell>
                    <TableCell className="text-xs whitespace-normal">
                      <div>{f.description}</div>
                      <div className="text-muted-foreground">{f.expected_client_behaviour}</div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Probes</CardTitle>
            <CardDescription>Behavioural checks on the request log and tool calls.</CardDescription>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Probe</TableHead>
                  <TableHead>Remediation</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {catalogue.probes.map((p) => (
                  <TableRow key={p.code}>
                    <TableCell className="align-top">
                      <div className="flex items-center gap-2">
                        <SeverityBadge severity={p.severity} />
                        <span className="font-mono text-xs">{p.code}</span>
                      </div>
                      <div className="mt-1 text-[11px] text-muted-foreground">
                        {p.layer} layer · per {p.scope}
                      </div>
                    </TableCell>
                    <TableCell className="text-xs whitespace-normal">
                      <div className="font-medium">{p.title}</div>
                      <div className="text-muted-foreground">{p.remediation}</div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Agent brains</CardTitle>
            <CardDescription>
              Scripted policies driving the agents&apos; real tool code (no model calls).
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {catalogue.brains.map((b) => (
              <div key={b.id}>
                <div className="flex items-center gap-2">
                  <span className="font-medium">{b.title}</span>
                  <span className="font-mono text-xs text-muted-foreground">{b.id}</span>
                </div>
                <p className="text-xs text-muted-foreground">{b.description}</p>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>
    </div>
  )
}

function PolicySummary({ client }: { client: ChaosClient }) {
  const p = client.policy
  return (
    <>
      {p.max_attempts} attempts · {p.base_delay_s}s × {p.multiplier} up to {p.max_delay_s}s ·{" "}
      {p.jitter} jitter · breaker {p.breaker_threshold ?? "off"} · deadline {p.deadline_s ?? "none"}
      s · timeout {p.timeout_s}s
    </>
  )
}
