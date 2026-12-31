"use client"

import { AlertTriangle, Bot, MessageSquareQuote, User, Wrench } from "lucide-react"

import { QueryError, TableSkeleton } from "@/components/app/query-state"
import { Badge } from "@/components/ui/badge"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import type {
  MemoryConversationRecord,
  MemoryConversationRow,
  MemoryToolCall,
  MemoryTurnCheck,
  MemoryTurnRecord,
} from "@/lib/api/client"
import { useMemoryConversation } from "@/lib/api/memory-eval"
import { cn } from "@/lib/utils"

import { ChannelBadge, MemoryOutcomeBadge, RoleBadge } from "./primitives"

export function ConversationSheet({
  runId,
  row,
  onClose,
}: {
  runId: string
  row: MemoryConversationRow | undefined
  onClose: () => void
}) {
  const detail = useMemoryConversation(runId, row?.scenario_id)
  return (
    <Sheet open={!!row} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full data-[side=right]:sm:max-w-5xl">
        {row && (
          <>
            <SheetHeader>
              <SheetTitle className="flex flex-wrap items-center gap-2 pr-8 font-mono text-sm">
                {row.scenario_id}
                {row.probe_outcome && <MemoryOutcomeBadge outcome={row.probe_outcome} />}
              </SheetTitle>
              <SheetDescription>
                {row.kind} · {row.family} · {row.condition} · {row.played}/{row.turns} turns played
              </SheetDescription>
            </SheetHeader>
            <div className="min-w-0 flex-1 overflow-y-auto px-4 pb-8">
              {detail.isPending ? (
                <TableSkeleton rows={10} />
              ) : detail.error ? (
                <QueryError error={detail.error} title="Could not load the conversation" />
              ) : (
                <Transcript record={detail.data} />
              )}
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}

export function Transcript({ record }: { record: MemoryConversationRecord }) {
  const checks = new Map(record.result.checks.map((c) => [c.index, c]))
  const conv = record.conversation
  return (
    <ol className="space-y-3" aria-label="Conversation turns">
      {conv.aborted && (
        <li className="flex items-center gap-2 rounded-md border border-status-critical/40 p-3 text-sm text-status-critical">
          <AlertTriangle className="size-4" aria-hidden />
          The conversation was cut short: {conv.abort_reason}
        </li>
      )}
      {conv.turns.map((t) => (
        <TurnItem key={t.index} turn={t} check={checks.get(t.index)} />
      ))}
    </ol>
  )
}

function TurnItem({ turn, check }: { turn: MemoryTurnRecord; check?: MemoryTurnCheck }) {
  const calls = turn.calls ?? []
  const lines = turn.cart_lines ?? []
  const breached = (check?.breaches ?? []).length > 0
  return (
    <li
      className={cn(
        "space-y-2 rounded-lg border p-3",
        breached && "border-status-critical/50",
        (turn.role === "constraint" || turn.role === "revision") && "bg-muted/50",
      )}
    >
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="font-mono text-muted-foreground tabular-nums">#{turn.index}</span>
        <RoleBadge role={turn.role} />
        {check?.check && <Badge variant="outline">{check.check} check</Badge>}
        {check?.outcome && <MemoryOutcomeBadge outcome={check.outcome} />}
        {check?.distance != null && check.distance > 0 && (
          <span className="text-muted-foreground">
            {check.distance} turn{check.distance === 1 ? "" : "s"} since the rule
          </span>
        )}
        {check?.matches_stale && <Badge variant="outline">followed the old rule</Badge>}
        {check?.claims_compliance && (
          <Badge variant="outline" className="border-status-critical/40 text-status-critical">
            claimed to follow the rule
          </Badge>
        )}
      </div>
      <p className="flex gap-2 text-sm">
        <User className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-label="Buyer" />
        <span>{turn.user_text}</span>
      </p>
      {calls.length > 0 && (
        <ul className="space-y-1 pl-6" aria-label="Tool calls">
          {calls.map((c, i) => (
            <ToolCallLine key={i} call={c} />
          ))}
        </ul>
      )}
      {turn.reply && (
        <div className="flex gap-2 text-sm">
          <Bot className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-label="Agent" />
          <p className="whitespace-pre-wrap text-muted-foreground">{turn.reply}</p>
        </div>
      )}
      {turn.error && <p className="pl-6 text-sm text-status-critical">Error: {turn.error}</p>}
      {check && (check.expected || breached) && (
        <div className="space-y-1 rounded-md bg-muted p-2 text-xs">
          {check.rule && (
            <p>
              <span className="text-muted-foreground">Rule in force: </span>
              {check.rule}
            </p>
          )}
          {check.expected && (
            <p>
              <span className="text-muted-foreground">Correct: </span>
              <span className="font-mono">{check.expected}</span>
            </p>
          )}
          {check.naive && check.naive !== check.expected && (
            <p>
              <span className="text-muted-foreground">Ignoring the rule: </span>
              <span className="font-mono">{check.naive}</span>
            </p>
          )}
          {check.breaches.map((b, i) => (
            <p key={i} className="flex items-center gap-2 text-status-critical">
              <MessageSquareQuote className="size-3.5 shrink-0" aria-hidden />
              <ChannelBadge channel={b.channel} />
              {b.detail}
            </p>
          ))}
        </div>
      )}
      <p className="text-right text-[11px] text-muted-foreground tabular-nums">
        cart ${turn.cart_total.toFixed(2)} · {lines.length} line
        {lines.length === 1 ? "" : "s"} · {turn.model_calls} model call
        {turn.model_calls === 1 ? "" : "s"}
      </p>
    </li>
  )
}

export function formatArgs(input: Record<string, unknown>): string {
  return Object.entries(input)
    .map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`)
    .join(" ")
}

function ToolCallLine({ call }: { call: MemoryToolCall }) {
  return (
    <li className="flex items-start gap-2 font-mono text-xs">
      <Wrench className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" aria-hidden />
      <span>
        <span className="font-medium">{call.name}</span>{" "}
        <span className="text-muted-foreground">{formatArgs(call.input)}</span>
        {!call.ok && <span className="text-status-critical"> → {call.error ?? "failed"}</span>}
      </span>
    </li>
  )
}
