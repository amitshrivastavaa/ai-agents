"use client"

import { useHealth } from "@/lib/api/hooks"
import { cn } from "@/lib/utils"

export function HealthIndicator() {
  const { data, isError, isPending } = useHealth()
  const state = isPending ? "checking" : isError ? "offline" : "online"
  return (
    <div
      className="flex items-center gap-2 px-2 py-1 text-xs text-muted-foreground group-data-[collapsible=icon]:justify-center"
      role="status"
      aria-live="polite"
    >
      <span
        className={cn(
          "size-2 shrink-0 rounded-full",
          state === "online" && "bg-emerald-500",
          state === "offline" && "bg-destructive",
          state === "checking" && "animate-pulse bg-muted-foreground",
        )}
      />
      <span className="truncate group-data-[collapsible=icon]:hidden">
        API {state}
        {data ? ` · v${data.version}` : ""}
      </span>
    </div>
  )
}
