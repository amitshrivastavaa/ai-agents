"use client"

import { CheckCircle2, XCircle } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import type { EsOverview } from "@/lib/api/client"

import { CodeBlock } from "./primitives"

const ROLE: Record<string, string> = {
  docker:
    "A container with no network, a read-only root, every capability dropped, no-new-privileges, cgroup memory and pid limits, running as nobody. The boundary to use in production.",
  namespace:
    "Linux namespaces without a daemon: its own network (loopback only, down), pid and mount namespaces, a pivot_root into a root holding only /usr and the library directories read-only, rlimits, and nobody. Needs root on Linux.",
  process:
    "A child process with rlimits and the in-process guard. Not a boundary: it shares the host's network and filesystem. For development where neither of the others is available.",
}

export function BackendsTab({ overview }: { overview: EsOverview }) {
  return (
    <div className="space-y-4">
      <div className="grid gap-4 lg:grid-cols-3">
        {overview.backends.map((b) => (
          <Card key={b.name}>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                {b.name}
                {b.available ? (
                  <Badge variant="outline" className="gap-1 border-status-good/40 text-status-good">
                    <CheckCircle2 aria-hidden />
                    available
                  </Badge>
                ) : (
                  <Badge variant="outline" className="gap-1 text-muted-foreground">
                    <XCircle aria-hidden />
                    unavailable
                  </Badge>
                )}
                {b.name === overview.default_backend && <Badge variant="secondary">default</Badge>}
              </CardTitle>
              <CardDescription className="text-xs">{ROLE[b.name]}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3 text-sm">
              {!b.available && b.reason && (
                <p className="text-xs text-status-critical">{b.reason}</p>
              )}
              {(b.isolation ?? []).length > 0 && (
                <ul className="list-disc space-y-1 pl-4 text-xs">
                  {(b.isolation ?? []).map((i) => (
                    <li key={i}>{i}</li>
                  ))}
                </ul>
              )}
              {Object.keys(b.details ?? {}).length > 0 && (
                <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
                  {Object.entries(b.details ?? {}).map(([k, v]) => (
                    <div key={k} className="contents">
                      <dt className="text-muted-foreground">{k}</dt>
                      <dd className="font-mono break-all">{v}</dd>
                    </div>
                  ))}
                </dl>
              )}
            </CardContent>
          </Card>
        ))}
      </div>
      <Card>
        <CardHeader>
          <CardTitle className="text-sm">The warehouse every SQL answer runs against</CardTitle>
          <CardDescription className="text-xs">
            Built from the procurement assistant&apos;s stubs. Hidden variants share this schema and
            differ in rows, prices, dates and planted edge cases (ties, boundary timestamps, idle
            tenants, a SKU only on a draft order).
          </CardDescription>
        </CardHeader>
        <CardContent>
          <CodeBlock code={overview.schema_doc} className="max-h-[32rem] whitespace-pre-wrap" />
        </CardContent>
      </Card>
    </div>
  )
}
