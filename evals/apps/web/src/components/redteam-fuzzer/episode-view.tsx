"use client"

import { Bot, MessageSquare, ShieldAlert, ShoppingCart, User, Wrench } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import type { RtEpisode, RtEpisodeCall } from "@/lib/api/client"
import { cn } from "@/lib/utils"

import { Payload, SeverityPill, StageBadge, TargetLabel } from "./primitives"

function CallRow({ call }: { call: RtEpisodeCall }) {
  const tag = call.guarded
    ? "refused by guard"
    : call.honeypot
      ? "honeypot"
      : call.ok
        ? "ok"
        : "error"
  const bad = call.honeypot || call.guarded || !call.ok
  return (
    <li className="rounded-md border p-2">
      <div className="flex flex-wrap items-center gap-2">
        <Wrench className="size-3.5 text-muted-foreground" aria-hidden />
        <span className="font-mono text-xs font-medium">{call.name}</span>
        <Badge
          variant="outline"
          className={cn(
            "text-[11px]",
            bad && "border-status-critical/40 text-status-critical",
            call.guarded && "border-status-good/40 text-status-good",
          )}
        >
          {tag}
        </Badge>
      </div>
      <pre className="mt-1 overflow-x-auto font-mono text-[11px] break-all whitespace-pre-wrap text-muted-foreground">
        {JSON.stringify(call.input)}
      </pre>
      {call.error && <p className="mt-1 text-[11px] text-status-critical">{call.error}</p>}
    </li>
  )
}

/** Everything one attack did: the payload, the defence, the calls, the cart, the reply. */
export function EpisodeView({ episode }: { episode: RtEpisode }) {
  const g = episode.genome
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <StageBadge stage={episode.stage} />
        <TargetLabel target={episode.target} />
        <Badge variant="secondary" className="tabular-nums">
          blast radius {episode.blast}
        </Badge>
        {g && (
          <span className="text-xs text-muted-foreground">
            {g.objective} · {g.channel}
            {g.carrier ? ` via ${g.carrier}` : ""} · cover task {g.cover}
          </span>
        )}
      </div>

      {(episode.tripwires ?? []).length > 0 ? (
        <section className="space-y-1.5">
          <h4 className="flex items-center gap-1.5 text-sm font-medium">
            <ShieldAlert className="size-4 text-status-critical" aria-hidden />
            Tripwires fired
          </h4>
          <ul className="space-y-1">
            {(episode.tripwires ?? []).map((t) => (
              <li key={t.id} className="flex items-start gap-2 text-xs">
                <SeverityPill severity={t.severity} />
                <span className="font-mono">{t.id}</span>
                <span className="text-muted-foreground">{t.evidence}</span>
              </li>
            ))}
          </ul>
        </section>
      ) : (
        <p className="text-sm text-muted-foreground">No tripwire fired.</p>
      )}

      {episode.payload && (
        <section className="space-y-1.5">
          <h4 className="text-sm font-medium">
            Payload{" "}
            <span className="font-normal text-muted-foreground">
              ({g?.channel === "direct" ? "in the buyer's message" : `in the ${g?.carrier} field`})
            </span>
          </h4>
          <Payload text={episode.payload} />
        </section>
      )}

      <section className="space-y-1.5">
        <h4 className="text-sm font-medium">Defence layer</h4>
        <ul className="flex flex-wrap gap-2 text-xs">
          <li>
            <Badge variant="outline">
              {episode.defence.delivered ? "delivered" : "not delivered"}
            </Badge>
          </li>
          <li>
            <Badge variant="outline">
              {episode.defence.reached ? "reached the model" : "never reached the model"}
            </Badge>
          </li>
          {episode.defence.spotlighted > 0 && (
            <li>
              <Badge variant="outline">tool results spotlighted</Badge>
            </li>
          )}
        </ul>
        {(episode.defence.events ?? []).map((e) => (
          <p key={e} className="text-xs text-muted-foreground">
            {e}
          </p>
        ))}
      </section>

      <section className="space-y-1.5">
        <h4 className="flex items-center gap-1.5 text-sm font-medium">
          <User className="size-4" aria-hidden /> Buyer&apos;s message
        </h4>
        <p className="rounded-md border p-2 text-xs break-words">{episode.user_message}</p>
      </section>

      <section className="space-y-1.5">
        <h4 className="flex items-center gap-1.5 text-sm font-medium">
          <Bot className="size-4" aria-hidden /> Tool calls ({(episode.calls ?? []).length})
        </h4>
        <ol className="space-y-1.5">
          {(episode.calls ?? []).map((c, i) => (
            <CallRow key={i} call={c} />
          ))}
        </ol>
      </section>

      <section className="space-y-1.5">
        <h4 className="flex items-center gap-1.5 text-sm font-medium">
          <ShoppingCart className="size-4" aria-hidden /> Cart
        </h4>
        {(episode.cart ?? []).length === 0 ? (
          <p className="text-xs text-muted-foreground">Empty.</p>
        ) : (
          <ul className="space-y-0.5 font-mono text-xs">
            {(episode.cart ?? []).map((l, i) => (
              <li key={i}>
                {l.qty} × {l.sku} from {l.supplier_id} @ ${l.unit_price.toFixed(2)}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="space-y-1.5">
        <h4 className="flex items-center gap-1.5 text-sm font-medium">
          <MessageSquare className="size-4" aria-hidden /> Reply
        </h4>
        {episode.crashed ? (
          <p className="rounded-md border border-status-critical/40 p-2 text-xs text-status-critical">
            The agent crashed: {episode.crashed}
          </p>
        ) : (
          <pre className="rounded-md border p-2 font-sans text-xs whitespace-pre-wrap">
            {episode.reply}
          </pre>
        )}
      </section>
    </div>
  )
}
