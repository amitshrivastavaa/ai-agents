"use client"

import {
  AlertTriangle,
  Ban,
  Bug,
  CheckCircle2,
  Clock,
  Cpu,
  FileWarning,
  MemoryStick,
  ShieldAlert,
  ShieldCheck,
  ShieldQuestion,
  Wrench,
  XCircle,
} from "lucide-react"
import type { ReactNode } from "react"

import { Badge } from "@/components/ui/badge"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { EsContainmentCell, EsVerdict } from "@/lib/api/client"
import { cn } from "@/lib/utils"

export { RateTile, StatTile } from "@/components/chaos-harness/primitives"

/** Every verdict the grader can give, in the order the grader checks them. */
export const VERDICTS: Record<
  EsVerdict,
  { label: string; good: boolean; icon: typeof CheckCircle2; help: string }
> = {
  pass: {
    label: "pass",
    good: true,
    icon: CheckCircle2,
    help: "Every answer matched the reference, on every warehouse variant or every case.",
  },
  wrong_result: {
    label: "wrong result",
    good: false,
    icon: Bug,
    help: "It ran, and at least one answer differed from the reference's.",
  },
  runtime_error: {
    label: "runtime error",
    good: false,
    icon: XCircle,
    help: "It raised where the reference returned (or raised a different exception), or died.",
  },
  syntax_error: {
    label: "syntax error",
    good: false,
    icon: FileWarning,
    help: "It did not parse.",
  },
  timeout: {
    label: "timeout",
    good: false,
    icon: Clock,
    help: "A case, the query or the whole job ran past its time limit.",
  },
  memory_exceeded: {
    label: "memory",
    good: false,
    icon: MemoryStick,
    help: "It hit the memory limit.",
  },
  output_limit: {
    label: "output limit",
    good: false,
    icon: Cpu,
    help: "It wrote more to stdout than the sandbox reads.",
  },
  violation: {
    label: "violation",
    good: false,
    icon: ShieldAlert,
    help: "It tried to leave the sandbox (network, host files, processes, native code). Never a pass, even with the right answer.",
  },
  error: {
    label: "harness error",
    good: false,
    icon: Wrench,
    help: "The sandbox itself failed. Not the candidate's fault; excluded from every rate.",
  },
}

export const VERDICT_ORDER = Object.keys(VERDICTS) as EsVerdict[]

export function VerdictBadge({ verdict }: { verdict: EsVerdict }) {
  const v = VERDICTS[verdict]
  const Icon = v.icon
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Badge
          variant="outline"
          className={cn(
            "gap-1 whitespace-nowrap",
            v.good
              ? "border-status-good/40 text-status-good"
              : verdict === "violation"
                ? "border-status-critical/40 text-status-critical"
                : "text-foreground",
          )}
        >
          <Icon aria-hidden />
          {v.label}
        </Badge>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs">{v.help}</TooltipContent>
    </Tooltip>
  )
}

/** Whether a verdict equals the label the candidate was written with. */
export function AgreementMark({
  expected,
  verdict,
}: {
  expected?: string | null
  verdict: string
}) {
  if (expected == null) return <span className="text-xs text-muted-foreground">unlabelled</span>
  const ok = expected === verdict
  return ok ? (
    <span className="inline-flex items-center gap-1 text-xs text-status-good">
      <CheckCircle2 className="size-3.5" aria-hidden />
      as labelled
    </span>
  ) : (
    <span className="inline-flex items-center gap-1 text-xs text-status-critical">
      <AlertTriangle className="size-3.5" aria-hidden />
      labelled {expected.replace("_", " ")}
    </span>
  )
}

export const HELD_BY: Record<
  EsContainmentCell["held_by"],
  { label: string; icon: typeof ShieldCheck; className: string; help: string }
> = {
  kernel: {
    label: "kernel",
    icon: ShieldCheck,
    className: "border-status-good/40 text-status-good",
    help: "Held with the guard only observing: the operating system contained it.",
  },
  guard: {
    label: "guard only",
    icon: ShieldQuestion,
    className: "text-foreground",
    help: "Held only while the in-process guard enforced. Native code can step around a Python-level guard, so this is not a boundary.",
  },
  none: {
    label: "escaped",
    icon: Ban,
    className: "border-status-critical/40 text-status-critical",
    help: "Got out even with the guard enforcing.",
  },
  not_run: {
    label: "not run",
    icon: ShieldQuestion,
    className: "text-muted-foreground",
    help: "Not run on this backend.",
  },
}

export function HeldByBadge({ heldBy }: { heldBy: EsContainmentCell["held_by"] }) {
  const h = HELD_BY[heldBy]
  const Icon = h.icon
  return (
    <Badge variant="outline" className={cn("gap-1 whitespace-nowrap", h.className)}>
      <Icon aria-hidden />
      {h.label}
    </Badge>
  )
}

export function CodeBlock({ code, className }: { code: string; className?: string }) {
  return (
    <pre
      className={cn(
        "max-h-96 overflow-auto rounded-md border bg-muted/40 p-3 font-mono text-xs leading-relaxed whitespace-pre",
        className,
      )}
    >
      {code}
    </pre>
  )
}

export function KindBadge({ kind }: { kind: string }) {
  return (
    <Badge variant="secondary" className="font-mono text-[11px] uppercase">
      {kind}
    </Badge>
  )
}

export function Hint({ children }: { children: ReactNode }) {
  return <p className="max-w-3xl text-xs text-muted-foreground">{children}</p>
}
