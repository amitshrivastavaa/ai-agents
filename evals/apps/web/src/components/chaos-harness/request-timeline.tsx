"use client"

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { RequestRecord } from "@/lib/api/client"
import { cn } from "@/lib/utils"

import { formatSeconds } from "./primitives"

/** A request that did not produce a usable answer (a 404 is an answer). */
export function requestFailed(r: RequestRecord): boolean {
  if (r.outcome !== "response") return true
  if (r.fault === "malformed_json" || r.fault === "schema_drift") return true
  return r.status != null && r.status >= 400 && r.status !== 404
}

function statusText(r: RequestRecord): string {
  if (r.outcome === "timeout") return "client timed out"
  if (r.outcome === "reset") return r.committed ? "reset after commit" : "connection reset"
  return `HTTP ${r.status ?? "?"}`
}

const HATCH =
  "repeating-linear-gradient(135deg, transparent 0 3px, color-mix(in oklab, var(--background) 55%, transparent) 3px 5px)"

/**
 * One row per agent tool call, one bar per HTTP request on the (virtual) clock.
 * Failed requests are red *and* hatched, so the encoding never rests on colour
 * alone; every bar has a tooltip and the full log is in the table beside it.
 */
export function RequestTimeline({
  requests,
  span,
  highlight,
}: {
  requests: readonly RequestRecord[]
  /** Shared x-axis extent in seconds, so control and chaos line up. */
  span?: number
  highlight?: ReadonlySet<number>
}) {
  if (requests.length === 0)
    return <p className="text-sm text-muted-foreground">No requests reached the backend.</p>
  const total = Math.max(span ?? 0, ...requests.map((r) => r.t_end), 0.001)
  const rows: { tag: string; items: RequestRecord[] }[] = []
  for (const r of requests) {
    const tag = r.tag ?? "setup"
    const row = rows.find((x) => x.tag === tag)
    if (row) row.items.push(r)
    else rows.push({ tag, items: [r] })
  }
  const pct = (v: number) => `${(v / total) * 100}%`
  const ticks = [0, total / 2, total]
  return (
    <figure className="space-y-1">
      <div className="space-y-1" role="list" aria-label="Requests per tool call over time">
        {rows.map((row) => (
          <div
            key={row.tag}
            className="grid grid-cols-[11rem_1fr] items-center gap-2"
            role="listitem"
          >
            <div className="truncate font-mono text-[11px] text-muted-foreground" title={row.tag}>
              {row.tag}
            </div>
            <div className="relative h-4 rounded-sm bg-viz-grid/40">
              {row.items.map((r) => {
                const failed = requestFailed(r)
                return (
                  <Tooltip key={r.seq}>
                    <TooltipTrigger asChild>
                      <button
                        type="button"
                        data-testid="request-bar"
                        data-failed={failed}
                        className={cn(
                          "absolute top-0 h-4 min-w-1.5 rounded-[3px] ring-2 ring-background focus-visible:outline-2",
                          failed ? "bg-viz-neg" : "bg-viz-1",
                          highlight?.has(r.seq) && "outline-2 outline-offset-1 outline-foreground",
                        )}
                        style={{
                          left: pct(r.t_start),
                          width: pct(Math.max(r.t_end - r.t_start, 0)),
                          backgroundImage: failed ? HATCH : undefined,
                        }}
                        aria-label={`request ${r.seq}: ${r.method} ${r.path}, ${statusText(r)}${r.fault ? `, fault ${r.fault}` : ""}`}
                      />
                    </TooltipTrigger>
                    <TooltipContent className="max-w-sm space-y-0.5 font-mono text-xs">
                      <div>
                        #{r.seq} {r.method} {r.path}
                      </div>
                      <div>
                        {statusText(r)}
                        {r.fault ? ` · fault ${r.fault}` : ""}
                        {r.retry_after_s != null ? ` · Retry-After ${r.retry_after_s}s` : ""}
                      </div>
                      <div>
                        {formatSeconds(r.t_start)} → {formatSeconds(r.t_end)}
                        {r.idempotency_key ? " · idempotency key" : ""}
                        {r.committed ? " · committed" : ""}
                        {r.replayed ? " · replayed" : ""}
                      </div>
                    </TooltipContent>
                  </Tooltip>
                )
              })}
            </div>
          </div>
        ))}
      </div>
      <div className="grid grid-cols-[11rem_1fr] gap-2" aria-hidden>
        <div />
        <div className="relative h-4 border-t border-viz-axis text-[10px] text-muted-foreground">
          {ticks.map((t, i) => (
            <span
              key={t}
              className={cn(
                "absolute top-0.5",
                i === 0 ? "left-0" : i === ticks.length - 1 ? "right-0" : "-translate-x-1/2",
              )}
              style={i === 1 ? { left: "50%" } : undefined}
            >
              {formatSeconds(t)}
            </span>
          ))}
        </div>
      </div>
      <figcaption className="flex flex-wrap gap-4 pt-1 text-xs text-muted-foreground">
        <span className="flex items-center gap-1.5">
          <span className="inline-block h-3 w-4 rounded-[3px] bg-viz-1" aria-hidden /> answered
        </span>
        <span className="flex items-center gap-1.5">
          <span
            className="inline-block h-3 w-4 rounded-[3px] bg-viz-neg"
            style={{ backgroundImage: HATCH }}
            aria-hidden
          />{" "}
          failed (fault, timeout, reset, 5xx)
        </span>
        <span>virtual time · waits and timeouts are exact</span>
      </figcaption>
    </figure>
  )
}
