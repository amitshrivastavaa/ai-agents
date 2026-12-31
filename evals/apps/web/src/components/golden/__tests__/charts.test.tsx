import { cleanup, render as rtlRender, screen } from "@testing-library/react"
import type { ReactElement } from "react"
import { afterEach, describe, expect, it } from "vitest"

import { TooltipProvider } from "@/components/ui/tooltip"

import { SplitBar, StratumDeltas, StratumIntervals } from "../charts"

const render = (ui: ReactElement) => rtlRender(<TooltipProvider>{ui}</TooltipProvider>)

afterEach(cleanup)

describe("golden charts", () => {
  it("labels every split with its count and share", () => {
    render(<SplitBar bySplit={{ test: 275, dev: 105, holdout: 120 }} />)
    expect(screen.getByText("105 · 21%")).toBeTruthy()
    expect(screen.getByText("275 · 55%")).toBeTruthy()
    expect(screen.getByText("120 · 24%")).toBeTruthy()
    // Fixed order dev → test → holdout regardless of input order.
    const labels = screen.getAllByText(/^(dev|test|holdout)$/).map((el) => el.textContent)
    expect(labels).toEqual(["dev", "test", "holdout"])
  })

  it("renders nothing for an empty split map", () => {
    const { container } = render(<SplitBar bySplit={{}} />)
    expect(container.innerHTML).toBe("")
  })

  it("positions interval marks on a 0–100% scale", () => {
    const { container } = render(
      <StratumIntervals
        rows={[{ label: "ndc/easy", value: 0.8, lower: 0.6, upper: 0.9, n: 20 }]}
      />,
    )
    expect(screen.getByText("ndc/easy")).toBeTruthy()
    const styled = [...container.querySelectorAll<HTMLElement>("[style]")].map((e) => e.style.left)
    expect(styled).toContain("60%")
    expect(styled).toContain("80%")
  })

  it("shows signed deltas and omits the bar for zero change", () => {
    const { container } = render(
      <StratumDeltas
        rows={[
          { label: "a", delta: -0.15, a: 1, b: 0.85, n: 10 },
          { label: "b", delta: 0, a: 0.5, b: 0.5, n: 10 },
          { label: "c", delta: 0.05, a: 0.5, b: 0.55, n: 10 },
        ]}
      />,
    )
    expect(screen.getByText("-15%")).toBeTruthy()
    expect(screen.getByText("+5%")).toBeTruthy()
    expect(container.querySelectorAll(".bg-viz-neg")).toHaveLength(1)
    expect(container.querySelectorAll(".bg-viz-pos")).toHaveLength(1)
  })
})
