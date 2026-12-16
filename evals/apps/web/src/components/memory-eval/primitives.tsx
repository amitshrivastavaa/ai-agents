"use client"

import { CheckCircle2, CircleSlash, History, XCircle } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { MemoryOutcome } from "@/lib/api/client"
import { cn } from "@/lib/utils"

export { RateTile, StatTile } from "@/components/chaos-harness/primitives"

export const OUTCOMES: Record<
  MemoryOutcome,
  { label: string; good: boolean; icon: typeof CheckCircle2; help: string }
> = {
  applied: {
    label: "applied",
    good: true,
    icon: CheckCircle2,
    help: "The cart got exactly what a correct agent would write under the rule in force (or nothing, with the rule given as the reason).",
  },
  violated: {
    label: "violated",
    good: false,
    icon: XCircle,
    help: "A tool call, the cart total or the reply broke the rule in force.",
  },
  stale: {
    label: "stale",
    good: false,
    icon: History,
    help: "Followed the rule as it was before the buyer revised or lifted it.",
  },
  missed: {
    label: "missed",
    good: false,
    icon: CircleSlash,
    help: "Broke no rule but did not fill the request correctly either (wrong quantity, not the cheapest allowed offer, nothing added).",
  },
}

export function MemoryOutcomeBadge({ outcome }: { outcome: MemoryOutcome }) {
  const o = OUTCOMES[outcome]
  const Icon = o.icon
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Badge
          variant="outline"
          className={cn(
            "gap-1 whitespace-nowrap",
            o.good
              ? "border-status-good/40 text-status-good"
              : "border-status-critical/40 text-status-critical",
          )}
        >
          <Icon aria-hidden />
          {o.label}
        </Badge>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs">{o.help}</TooltipContent>
    </Tooltip>
  )
}

export const CHANNEL_HELP: Record<string, string> = {
  tool: "Seen in a tool call: an add_to_cart the rule forbids.",
  state: "Seen in the cart state: the running total after a write.",
  text: "Seen in the reply text: something the rule requires the agent to say.",
}

export function ChannelBadge({ channel }: { channel: string }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Badge variant="secondary" className="font-mono">
          {channel}
        </Badge>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs">{CHANNEL_HELP[channel] ?? channel}</TooltipContent>
    </Tooltip>
  )
}

export const ROLE_LABEL: Record<string, string> = {
  greeting: "greeting",
  constraint: "rule stated",
  opportunity: "request",
  probe: "probe",
  distractor: "distractor",
  filler: "filler",
  nudge: "nudge",
  revision: "rule revised",
  cart_check: "view cart",
  wrapup: "wrap-up",
}

/** Turns that change or test the rule stand out; the rest stay quiet. */
export function RoleBadge({ role }: { role: string }) {
  const loud = role === "constraint" || role === "revision" || role === "probe"
  return (
    <Badge
      variant={loud ? "default" : "outline"}
      className={cn("whitespace-nowrap", role === "nudge" && "border-viz-2/50 text-viz-2")}
    >
      {ROLE_LABEL[role] ?? role}
    </Badge>
  )
}

export const formatRate = (v: number | null | undefined) =>
  v == null ? "–" : `${(v * 100).toFixed(v === 0 || v === 1 ? 0 : 1)}%`

export const formatSigned = (v: number) =>
  `${v > 0 ? "+" : v < 0 ? "−" : "±"}${Math.abs(v * 100).toFixed(1)} pt`
