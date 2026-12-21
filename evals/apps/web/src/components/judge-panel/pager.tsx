"use client"

import { Button } from "@/components/ui/button"

import { fmtInt } from "./primitives"

export function Pager({
  offset,
  limit,
  total,
  onChange,
}: {
  offset: number
  limit: number
  total: number
  onChange: (offset: number) => void
}) {
  return (
    <div className="flex items-center justify-between text-sm">
      <span className="text-muted-foreground">
        {total === 0 ? "0" : `${fmtInt(offset + 1)}–${fmtInt(Math.min(offset + limit, total))}`} of{" "}
        {fmtInt(total)}
      </span>
      <div className="flex gap-2">
        <Button
          variant="outline"
          size="sm"
          disabled={offset === 0}
          onClick={() => onChange(Math.max(0, offset - limit))}
        >
          Previous
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={offset + limit >= total}
          onClick={() => onChange(offset + limit)}
        >
          Next
        </Button>
      </div>
    </div>
  )
}

/** Row props that make a table row open a detail view by mouse or keyboard. */
export function openable(label: string, open: () => void) {
  return {
    className: "cursor-pointer",
    tabIndex: 0,
    "aria-label": label,
    onClick: open,
    onKeyDown: (e: React.KeyboardEvent) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault()
        open()
      }
    },
  }
}
