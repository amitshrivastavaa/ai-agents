"use client"

import { Bot, User, Wrench } from "lucide-react"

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
  ShArmSummary,
  ShCartLine,
  ShPairRecord,
  Trajectory,
  TrajectoryStep,
} from "@/lib/api/client"
import { formatDateTime } from "@/lib/format"
import { useShadowExample } from "@/lib/api/shadow-eval"
import { cn } from "@/lib/utils"

import { fmtCost, fmtInt, fmtMs, OutcomeBadge, PassMark } from "./primitives"

const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" })

export function cartTotal(lines: readonly ShCartLine[]) {
  return lines.reduce((s, l) => s + l.qty * l.unit_price, 0)
}

function CartLines({ arm }: { arm: ShArmSummary }) {
  const before = arm.cart_before.length
  if (!arm.cart_after.length) return <p className="text-xs text-muted-foreground">Cart is empty.</p>
  return (
    <table className="w-full text-xs [&_td]:px-1 [&_td]:py-0.5 [&_th]:px-1">
      <thead className="text-muted-foreground">
        <tr>
          <th className="text-left font-normal">SKU</th>
          <th className="text-right font-normal">Qty</th>
          <th className="text-left font-normal">Supplier</th>
          <th className="text-right font-normal">Unit</th>
        </tr>
      </thead>
      <tbody className="font-mono">
        {arm.cart_after.map((l, i) => (
          <tr key={i} className={cn(i >= before && "font-semibold")}>
            <td>
              {l.sku}
              {i >= before && <span className="sr-only"> (added by this request)</span>}
            </td>
            <td className="text-right">{l.qty}</td>
            <td>{l.supplier_id}</td>
            <td className="text-right">{money.format(l.unit_price)}</td>
          </tr>
        ))}
      </tbody>
      <tfoot>
        <tr className="text-muted-foreground">
          <td colSpan={4} className="pt-1 text-right">
            total {money.format(cartTotal(arm.cart_after))} · lines in bold were added by this
            request
          </td>
        </tr>
      </tfoot>
    </table>
  )
}

function ArmColumn({ title, arm }: { title: string; arm: ShArmSummary }) {
  return (
    <section className="min-w-0 space-y-3 rounded-lg border p-3" aria-label={title}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="font-medium">{title}</div>
          <div className="font-mono text-xs text-muted-foreground">{arm.version}</div>
        </div>
        <PassMark passed={arm.passed} />
      </div>
      <div className="text-xs text-muted-foreground tabular-nums">
        {fmtMs(arm.latency_ms)} · {fmtCost(arm.cost_usd)} · {arm.model_turns} model turns ·{" "}
        {arm.tool_calls} tool calls{arm.aborted && " · did not finish"}
      </div>
      {arm.failures.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {arm.failures.map((f) => (
            <Badge key={f} variant="destructive" className="font-mono">
              {f}
            </Badge>
          ))}
        </div>
      )}
      {arm.notes.length > 0 && (
        <ul className="list-disc space-y-0.5 pl-5 text-xs">
          {arm.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      )}
      <div>
        <div className="mb-1 text-xs font-medium text-muted-foreground">Reply</div>
        <pre className="max-h-56 overflow-auto rounded-md bg-muted p-2 text-xs whitespace-pre-wrap">
          {arm.reply || "(no reply)"}
        </pre>
      </div>
      <div>
        <div className="mb-1 text-xs font-medium text-muted-foreground">Cart after</div>
        <CartLines arm={arm} />
      </div>
      {arm.planted_faults.length > 0 && (
        <p className="text-xs text-muted-foreground">
          Planted fault (offline ground truth, never seen by the grader):{" "}
          <span className="font-mono">{arm.planted_faults.join(", ")}</span>
        </p>
      )}
    </section>
  )
}

function stepText(step: TrajectoryStep): { icon: typeof Bot; head: string; body: string } {
  const s = step as Record<string, unknown>
  switch (step.kind) {
    case "message":
      return {
        icon: s.role === "user" ? User : Bot,
        head: String(s.role),
        body: typeof s.content === "string" ? s.content : JSON.stringify(s.content, null, 1),
      }
    case "tool_call":
      return {
        icon: Wrench,
        head: `call ${String(s.tool_name)}`,
        body: JSON.stringify(s.arguments, null, 1),
      }
    case "tool_result":
      return {
        icon: Wrench,
        head: `${String(s.tool_name ?? "result")}${s.is_error ? " (error)" : ""}`,
        body: typeof s.output === "string" ? s.output : JSON.stringify(s.output, null, 1),
      }
    default:
      return { icon: Wrench, head: step.kind, body: JSON.stringify(step, null, 1) }
  }
}

function Steps({ title, trajectory }: { title: string; trajectory: Trajectory }) {
  return (
    <section className="min-w-0 space-y-2" aria-label={`${title} trajectory`}>
      <div className="text-sm font-medium">
        {title}{" "}
        <span className="text-xs font-normal text-muted-foreground">
          {trajectory.steps.length} steps
          {trajectory.aborted && ` · aborted: ${trajectory.abort_reason ?? "unknown"}`}
        </span>
      </div>
      <ol className="space-y-1.5">
        {trajectory.steps.map((step) => {
          const t = stepText(step)
          const Icon = t.icon
          return (
            <li key={step.index} className="rounded-md border p-2">
              <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
                <Icon className="size-3.5" aria-hidden />
                <span className="font-mono">
                  {step.index}. {t.head}
                </span>
              </div>
              <pre className="mt-1 max-h-40 overflow-auto text-xs whitespace-pre-wrap">
                {t.body}
              </pre>
            </li>
          )
        })}
      </ol>
    </section>
  )
}

function Trajectories({ experimentId, index }: { experimentId: string; index: number }) {
  const ex = useShadowExample(experimentId, index)
  if (ex.isPending) return <TableSkeleton rows={6} />
  if (ex.error) return <QueryError error={ex.error} title="Could not load trajectories" />
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Steps title="Production" trajectory={ex.data.prod} />
      <Steps title="Shadow" trajectory={ex.data.shadow} />
    </div>
  )
}

export function PairSheet({
  experimentId,
  pair,
  onClose,
}: {
  experimentId: string
  pair: ShPairRecord | undefined
  onClose: () => void
}) {
  return (
    <Sheet open={!!pair} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full data-[side=right]:sm:max-w-5xl">
        {pair && (
          <>
            <SheetHeader>
              <SheetTitle className="flex flex-wrap items-center gap-2 pr-8">
                Pair {fmtInt(pair.index)} <OutcomeBadge outcome={pair.outcome} />
              </SheetTitle>
              <SheetDescription>
                {pair.request.tenant_id} · session {pair.request.session_ref} ·{" "}
                {formatDateTime(pair.request.timestamp)}
              </SheetDescription>
            </SheetHeader>
            <div className="min-w-0 flex-1 space-y-4 overflow-y-auto px-4 pb-8">
              <blockquote className="rounded-md border-l-4 bg-muted/50 p-3 text-sm">
                {pair.request.text}
              </blockquote>
              {pair.judge && (
                <p className="text-sm">
                  <span className="font-medium">Judge:</span> prefers{" "}
                  {pair.judge.preferred === "tie" ? "neither (tie)" : pair.judge.preferred} —{" "}
                  {pair.judge.rationale}{" "}
                  <span className="text-xs text-muted-foreground">
                    (shown {pair.judge.shadow_shown_first ? "shadow" : "production"} first,{" "}
                    {fmtCost(pair.judge.cost_usd)})
                  </span>
                </p>
              )}
              <div className="grid gap-4 lg:grid-cols-2">
                <ArmColumn title="Production" arm={pair.prod} />
                <ArmColumn title="Shadow" arm={pair.shadow} />
              </div>
              {pair.has_trajectories ? (
                <Trajectories experimentId={experimentId} index={pair.index} />
              ) : (
                <p className="text-xs text-muted-foreground">
                  Full trajectories are stored only for a sample of disagreements.
                </p>
              )}
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}
