"use client"

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { ShExperiment, ShOverview } from "@/lib/api/client"

import { fmtCost, fmtInt, fmtMs, fmtShare, StatTile } from "./primitives"

function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-4 border-b py-1.5 text-sm last:border-0">
      <dt className="text-muted-foreground">{k}</dt>
      <dd className="text-right tabular-nums">{v}</dd>
    </div>
  )
}

const MIX_LABEL: Record<string, (v: number) => string> = {
  requests: fmtInt,
  sessions: fmtInt,
  tenants: fmtInt,
  items: fmtInt,
  multi_item_share: (v) => fmtShare(v),
  named_supplier_share: (v) => fmtShare(v),
  unknown_product_share: (v) => fmtShare(v),
  controlled_share: (v) => fmtShare(v),
}

/** `multi_item_share` → "Multi item share". */
function sentenceCase(key: string): string {
  const s = key.replaceAll("_", " ")
  return s.charAt(0).toUpperCase() + s.slice(1)
}

export function SetupTab({ exp, overview }: { exp: ShExperiment; overview: ShOverview }) {
  const r = exp.routing
  const iso = exp.isolation
  const j = exp.judge
  const p = exp.planted
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle>Routing</CardTitle>
          <CardDescription>
            A salted hash of the {r.unit} id picks the shadowed share, so a {r.unit} is either fully
            mirrored or not at all, and raising the rate only adds {r.unit}s.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <dl>
            <Row k="Target rate" v={fmtShare(r.rate)} />
            <Row
              k={`Shadowed ${r.unit}s`}
              v={`${fmtInt(r.shadowed_units)} of ${fmtInt(r.units)} (${fmtShare(r.unit_share, 2)}; 95% CI ${fmtShare(r.unit_share_lower, 2)}–${fmtShare(r.unit_share_upper, 2)})`}
            />
            <Row
              k="Shadowed requests"
              v={`${fmtInt(r.shadowed_requests)} of ${fmtInt(r.requests)}`}
            />
            <Row
              k={`${r.unit[0].toUpperCase()}${r.unit.slice(1)}s split across arms`}
              v={fmtInt(r.sticky_violations)}
            />
            <Row k="Salt" v={<span className="font-mono">{r.salt}</span>} />
          </dl>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Isolation</CardTitle>
          <CardDescription>
            The shadow writes to a sandboxed fork of the cart. Production&apos;s cart store keeps a
            write journal tagged with the arm and request, and every shadow run is audited against
            it.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <dl>
            <Row k="Shadow runs audited" v={fmtInt(iso.shadow_runs_audited)} />
            <Row
              k="Production writes by shadow runs"
              v={
                <span
                  className={
                    iso.violation_count === 0 ? "text-status-good" : "text-status-critical"
                  }
                >
                  {fmtInt(iso.violation_count)}
                </span>
              }
            />
            <Row k="Production carts" v={fmtInt(iso.prod_carts)} />
            <Row
              k="Production state fingerprint"
              v={<span className="font-mono text-xs">{iso.prod_fingerprint.slice(0, 16)}</span>}
            />
            <Row k="Pseudonymisation key" v={exp.pii_key_source} />
          </dl>
          {iso.violations.length > 0 && (
            <p className="mt-2 text-xs text-status-critical">
              First violations:{" "}
              {iso.violations
                .slice(0, 5)
                .map((v) => `${v.request_id} (${v.writes} writes)`)
                .join(", ")}
            </p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Pairwise judge</CardTitle>
          <CardDescription>
            A seeded uniform sample of pairs, shown in random order. A call starts only if its
            worst-case cost still fits the budget, so spend can never pass the cap.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {j ? (
            <dl>
              <Row k="Judge" v={j.judge} />
              <Row k="Sample rate" v={fmtShare(j.rate)} />
              <Row k="Judged / sampled" v={`${fmtInt(j.judged)} / ${fmtInt(j.sampled)}`} />
              <Row
                k={`Spend (${j.cost_kind})`}
                v={`${fmtCost(j.spent_usd)} of ${fmtCost(j.budget_usd)}`}
              />
              <Row
                k="Budget exhausted"
                v={j.exhausted_at_pair != null ? `at pair ${fmtInt(j.exhausted_at_pair)}` : "no"}
              />
              <Row
                k="Prefers shadow / production / tie"
                v={`${fmtInt(j.prefer_shadow)} / ${fmtInt(j.prefer_prod)} / ${fmtInt(j.ties)}`}
              />
              {j.errors > 0 && <Row k="Judge errors" v={fmtInt(j.errors)} />}
            </dl>
          ) : (
            <p className="text-sm text-muted-foreground">The judge was off for this experiment.</p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Traffic</CardTitle>
          <CardDescription>
            {exp.traffic_source} · fingerprint{" "}
            <span className="font-mono">{exp.traffic_fingerprint.slice(0, 12)}</span>
          </CardDescription>
        </CardHeader>
        <CardContent>
          <dl>
            {Object.entries(exp.traffic_mix).map(([k, v]) =>
              typeof v === "number" ? (
                <Row
                  key={k}
                  k={sentenceCase(k)}
                  v={(MIX_LABEL[k] ?? ((x: number) => x.toLocaleString()))(v)}
                />
              ) : null,
            )}
          </dl>
        </CardContent>
      </Card>

      {p && (
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Planted truth (offline only)</CardTitle>
            <CardDescription>
              Each offline version plants faults at known rates. This is the check that the online
              grader fails exactly the faulty runs: no fault-free run may be graded as failing.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <StatTile
                label="Fault-free runs"
                value={fmtInt(p.clean_runs)}
                help="Runs (either arm) where no planted fault fired."
              />
              <StatTile
                label="…graded failing"
                value={fmtInt(p.clean_runs_failed)}
                help="Grader false positives. Must be 0."
              />
              <StatTile
                label="Runs with a fault"
                value={fmtInt(p.prod_fault_runs + p.shadow_fault_runs)}
                help={`${fmtInt(p.prod_fault_runs)} production, ${fmtInt(p.shadow_fault_runs)} shadow.`}
              />
              <StatTile
                label="…graded failing"
                value={fmtInt(p.fault_runs_failed)}
                help="A DEA-note fault only fails when a controlled item is added, so not every faulty run fails."
              />
            </div>
            <div className="w-0 min-w-full overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Fault</TableHead>
                    <TableHead>What it does</TableHead>
                    <TableHead className="text-right">Fired</TableHead>
                    <TableHead className="text-right">Graded failing</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {Object.entries(p.by_fault).map(([k, d]) => (
                    <TableRow key={k}>
                      <TableCell className="font-mono text-xs">{k}</TableCell>
                      <TableCell className="text-sm whitespace-normal">
                        {overview.faults.find((f) => f.kind === k)?.description ?? ""}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{fmtInt(d.runs)}</TableCell>
                      <TableCell className="text-right tabular-nums">{fmtInt(d.failed)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </CardContent>
        </Card>
      )}

      <Card className="lg:col-span-2">
        <CardHeader>
          <CardTitle>Versions</CardTitle>
          <CardDescription>
            Offline versions and the behaviour they plant. A live candidate is{" "}
            <code>model:&lt;id&gt;</code> and needs an API key and a spend cap.
          </CardDescription>
        </CardHeader>
        <CardContent className="w-0 min-w-full overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Version</TableHead>
                <TableHead>Description</TableHead>
                <TableHead>Planted faults</TableHead>
                <TableHead className="text-right">First-token latency</TableHead>
                <TableHead className="text-right">Reasoning tokens / turn</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {overview.versions.map((v) => (
                <TableRow
                  key={v.id}
                  className={
                    v.id === exp.candidate_version.id || v.id === exp.prod_version.id
                      ? "bg-muted/50"
                      : undefined
                  }
                >
                  <TableCell className="font-mono text-xs">
                    {v.id}
                    {v.id === exp.prod_version.id && " (production)"}
                    {v.id === exp.candidate_version.id && " (shadow)"}
                  </TableCell>
                  <TableCell className="min-w-[18rem] text-sm whitespace-normal">
                    {v.description || v.label}
                  </TableCell>
                  <TableCell className="max-w-[16rem] font-mono text-xs whitespace-normal">
                    {Object.entries(v.faults ?? {})
                      .map(([k, rate]) => `${k} ${fmtShare(rate as number)}`)
                      .join(", ") || "none"}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {fmtMs(v.telemetry?.ttft_ms)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {fmtInt(v.telemetry?.thinking_tokens ?? 0)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  )
}
