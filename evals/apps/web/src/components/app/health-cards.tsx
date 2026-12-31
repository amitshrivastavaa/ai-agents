"use client"

import { CheckCircle2, CircleDashed, XCircle } from "lucide-react"

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { useHealth, useRuns } from "@/lib/api/hooks"
import { PROJECTS } from "@/lib/projects"

const PROVIDER_LABEL: Record<string, string> = {
  anthropic: "Anthropic",
  openai: "OpenAI",
  google: "Google",
}

function Stat({ label, value, hint }: { label: string; value: React.ReactNode; hint?: string }) {
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardDescription>{label}</CardDescription>
        <CardTitle className="text-2xl tabular-nums">{value}</CardTitle>
      </CardHeader>
      {hint && <CardContent className="text-xs text-muted-foreground">{hint}</CardContent>}
    </Card>
  )
}

export function HealthCards() {
  const health = useHealth()
  const runs = useRuns()
  const ready = PROJECTS.filter((p) => p.status === "ready").length
  const providers = health.data ? Object.entries(health.data.providers) : []

  return (
    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
      <Stat label="Projects ready" value={`${ready} / ${PROJECTS.length}`} hint="Build progress" />
      <Stat
        label="Recorded runs"
        value={runs.isPending ? <Skeleton className="h-8 w-12" /> : (runs.data?.length ?? "—")}
        hint="Most recent 50"
      />
      <Stat
        label="API"
        value={
          health.isPending ? (
            <Skeleton className="h-8 w-20" />
          ) : health.isError ? (
            <span className="text-destructive">Offline</span>
          ) : (
            "Online"
          )
        }
        hint={
          health.data ? `v${health.data.version} · schema ${health.data.schema_version}` : undefined
        }
      />
      <Card>
        <CardHeader className="pb-2">
          <CardDescription>Model providers</CardDescription>
        </CardHeader>
        <CardContent className="space-y-1.5 text-sm">
          {health.isPending && <Skeleton className="h-14 w-full" />}
          {health.isError && <p className="text-muted-foreground">Unavailable</p>}
          {providers.map(([name, configured]) => (
            <div key={name} className="flex items-center gap-2">
              {configured ? (
                <CheckCircle2 className="size-4 text-emerald-500" aria-hidden />
              ) : (
                <XCircle className="size-4 text-muted-foreground" aria-hidden />
              )}
              {PROVIDER_LABEL[name] ?? name}
              <span className="ml-auto text-xs text-muted-foreground">
                {configured ? "key set" : "not configured"}
              </span>
            </div>
          ))}
          {!health.isPending && !health.isError && providers.length === 0 && (
            <CircleDashed className="size-4" />
          )}
        </CardContent>
      </Card>
    </div>
  )
}
