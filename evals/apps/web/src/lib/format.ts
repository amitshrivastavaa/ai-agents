import type { Estimate } from "./api/client"

const pct = new Intl.NumberFormat("en-US", { style: "percent", maximumFractionDigits: 1 })
const usd = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 4,
})
const dateTime = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" })

export const formatPercent = (v: number) => pct.format(v)
export const formatUsd = (v: number) => usd.format(v)
export const formatDateTime = (iso: string) => dateTime.format(new Date(iso))

/** "82.0% [74.1%, 88.0%]" — estimates are always shown with their interval. */
export function formatEstimate(e: Estimate): string {
  return `${pct.format(e.value)} [${pct.format(e.lower)}, ${pct.format(e.upper)}]`
}
