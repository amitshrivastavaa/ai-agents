"use client"

import { Bot, Check, Copy, Loader2, RotateCcw, Wrench } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { QueryError, TableSkeleton } from "@/components/app/query-state"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import type { FtEvent, FtMessage, FtOverview } from "@/lib/api/client"
import { type EpisodeKey, useFtTrajectory, useReplay } from "@/lib/api/framework-teardown"
import { cn } from "@/lib/utils"

import { armLabel, envLabel, fmtParams, OUTCOME_LABEL, OutcomeChip } from "./primitives"

/** One episode: its score, every event in order, and a replay that compares hashes. */
export function TrajectorySheet({
  studyId,
  episode,
  overview,
  onClose,
}: {
  studyId: string
  episode: EpisodeKey | undefined
  overview: FtOverview
  onClose: () => void
}) {
  const traj = useFtTrajectory(studyId, episode)
  const replay = useReplay(studyId)
  const [copied, setCopied] = useState(false)
  const t = traj.data
  const close = () => {
    replay.reset()
    onClose()
  }
  return (
    <Sheet open={!!episode} onOpenChange={(o) => !o && close()}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-3xl">
        <SheetHeader>
          <SheetTitle className="text-base">
            {episode ? `${armLabel(overview, episode.probe, episode.arm)}` : ""}
          </SheetTitle>
          <SheetDescription>
            {episode &&
              `${episode.probe} · ${envLabel(episode.env)} · ${fmtParams(episode.params)} · seed ${episode.seed}`}
          </SheetDescription>
        </SheetHeader>
        <div className="space-y-5 px-4 pb-6">
          {traj.isPending ? (
            <TableSkeleton rows={8} />
          ) : traj.error ? (
            <QueryError error={traj.error} title="Could not load the trajectory" />
          ) : !t ? null : (
            <>
              <section className="space-y-2">
                <h3 className="text-sm font-medium">Score</h3>
                <dl className="grid grid-cols-1 gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
                  {Object.entries(t.record.score ?? {}).map(([k, v]) => (
                    <div key={k} className="flex justify-between gap-2 border-b py-1">
                      <dt className="text-muted-foreground">
                        {OUTCOME_LABEL[k] ?? k.replaceAll("_", " ")}
                      </dt>
                      <dd>
                        <OutcomeChip value={v} />
                      </dd>
                    </div>
                  ))}
                </dl>
              </section>

              <section className="space-y-2">
                <h3 className="text-sm font-medium">Reproduce</h3>
                <div className="flex items-start gap-2">
                  <code className="flex-1 rounded-md border bg-muted/40 p-2 font-mono text-xs break-all">
                    {t.replay_command}
                  </code>
                  <Button
                    variant="outline"
                    size="icon"
                    aria-label="Copy command"
                    onClick={() => {
                      void navigator.clipboard?.writeText(t.replay_command)
                      setCopied(true)
                      setTimeout(() => setCopied(false), 1500)
                    }}
                  >
                    {copied ? <Check /> : <Copy />}
                  </Button>
                </div>
                <div className="flex flex-wrap items-center gap-3">
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={replay.isPending}
                    onClick={() =>
                      episode && replay.mutate(episode, { onError: (e) => toast.error(e.message) })
                    }
                  >
                    {replay.isPending ? <Loader2 className="animate-spin" /> : <RotateCcw />}
                    Replay now
                  </Button>
                  <span className="font-mono text-xs text-muted-foreground">
                    hash {t.hash.slice(0, 16)}
                  </span>
                </div>
                {replay.data && (
                  <Alert variant={replay.data.identical ? "default" : "destructive"}>
                    <AlertTitle>
                      {replay.data.identical
                        ? "Replayed: identical trajectory"
                        : "Replayed: the trajectory differs"}
                    </AlertTitle>
                    <AlertDescription>
                      {replay.data.identical
                        ? `Same hash in ${replay.data.seconds} s.`
                        : `Stored ${replay.data.stored_hash.slice(0, 12)}, replayed ${replay.data.replayed_hash?.slice(0, 12) ?? "none"} (${replay.data.status}). Timing-dependent probes (resume, inflight) can differ between runs; the reference loop never should.`}
                    </AlertDescription>
                  </Alert>
                )}
              </section>

              <section className="space-y-2">
                <h3 className="text-sm font-medium">
                  Events{" "}
                  <span className="font-normal text-muted-foreground">
                    ({t.events.filter((e) => e.type === "model").length} model calls,{" "}
                    {t.events.filter((e) => e.type === "tool").length} tool attempts)
                  </span>
                </h3>
                <ol className="space-y-2">
                  {t.events.map((e) => (
                    <EventRow key={e.index} e={e} />
                  ))}
                </ol>
              </section>
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}

function EventRow({ e }: { e: FtEvent }) {
  if (e.type === "model")
    return (
      <li className="rounded-md border p-3 text-sm">
        <div className="flex items-center gap-2">
          <Bot className="size-4 text-muted-foreground" />
          <span className="font-medium">Model call</span>
          <span className="text-xs text-muted-foreground">{e.input_count} messages in</span>
          {e.error && (
            <Badge variant="outline" className="text-status-critical">
              {e.error}
            </Badge>
          )}
        </div>
        {e.input && e.input.length > 0 && (
          <details className="mt-2">
            <summary className="cursor-pointer text-xs text-muted-foreground">
              Input the runtime sent
            </summary>
            <ol className="mt-2 space-y-1">
              {e.input.map((m, i) => (
                <li key={i}>
                  <MessageView m={m} />
                </li>
              ))}
            </ol>
          </details>
        )}
        {e.output && (
          <div className="mt-2">
            <MessageView m={e.output} />
          </div>
        )}
      </li>
    )
  if (e.type === "tool")
    return (
      <li className="rounded-md border p-3 text-sm">
        <div className="flex flex-wrap items-center gap-2">
          <Wrench className="size-4 text-muted-foreground" />
          <span className="font-mono">{e.name}</span>
          <span className="font-mono text-xs break-all text-muted-foreground">
            {JSON.stringify(e.args ?? {})}
          </span>
        </div>
        <p className={cn("mt-1 font-mono text-xs break-words", e.error && "text-status-critical")}>
          → {e.error ? `error: ${e.error}` : clip(e.result ?? "", 280)}
        </p>
      </li>
    )
  return (
    <li className="rounded-md border border-dashed px-3 py-2 text-xs text-muted-foreground">
      {e.type}
      {e.what ? `: ${e.what}` : ""}
    </li>
  )
}

function MessageView({ m }: { m: FtMessage }) {
  return (
    <div className="rounded bg-muted/40 px-2 py-1.5 text-xs">
      <span className="mr-2 font-medium uppercase">{m.role}</span>
      {m.status && <span className="mr-2 text-status-critical">{m.status}</span>}
      <span className="whitespace-pre-wrap">{clip(m.content, 600)}</span>
      {(m.tool_calls ?? []).map((c, i) => (
        <div key={i} className="mt-1 font-mono break-all text-muted-foreground">
          → {String(c.name)}({JSON.stringify(c.args ?? {})})
        </div>
      ))}
    </div>
  )
}

const clip = (s: string, n: number) => (s.length > n ? `${s.slice(0, n)}… (${s.length} chars)` : s)
