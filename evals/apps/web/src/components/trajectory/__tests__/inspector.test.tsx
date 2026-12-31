import { cleanup, fireEvent, render as rtlRender, screen, within } from "@testing-library/react"
import type { ReactElement } from "react"
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest"

import { TooltipProvider } from "@/components/ui/tooltip"
import type { Estimate, SimulationOut } from "@/lib/api/client"

import { indexExplanation, TrajectoryInspector } from "../inspector"
import { bySeverity, EstimateBar, VerdictBadge } from "../primitives"
import fixture from "./fixture-wrong-supplier.json"

// A real /simulate response: procurement case, wrong-supplier fault.
const sim = fixture as unknown as SimulationOut

const render = (ui: ReactElement) => rtlRender(<TooltipProvider>{ui}</TooltipProvider>)

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn()
})
afterEach(cleanup)

describe("indexExplanation", () => {
  it("maps each call and its result, and anchors result findings on the call", () => {
    const idx = indexExplanation(sim.explanation)
    for (const call of sim.explanation.calls) {
      expect(idx.callByStep.get(call.step_index)).toBe(call)
      if (call.result_index != null)
        expect(idx.callOfResult.get(call.result_index)).toBe(call.step_index)
    }
    const anchored = [...idx.findingsAt.values()].flat()
    expect(anchored.length + idx.unanchored.length).toBe(sim.explanation.grade.findings.length)
    // No finding is pinned to a tool_result row (those render inside their call).
    for (const at of idx.findingsAt.keys()) expect(idx.callOfResult.has(at)).toBe(false)
  })

  it("orders findings at a step most severe first", () => {
    const idx = indexExplanation(sim.explanation)
    for (const fs of idx.findingsAt.values())
      expect(fs.map((f) => f.severity)).toEqual(bySeverity(fs).map((f) => f.severity))
  })
})

describe("TrajectoryInspector", () => {
  it("renders the verdict, every tool call, and the state diff", () => {
    render(<TrajectoryInspector trajectory={sim.trajectory} explanation={sim.explanation} />)
    expect(screen.getAllByText("fail").length).toBeGreaterThan(0)
    for (const call of sim.explanation.calls)
      expect(screen.getAllByText(call.tool).length).toBeGreaterThan(0)
    expect(screen.getByText("wrong args")).toBeTruthy()
    expect(screen.getByText("lines.0.supplier_id")).toBeTruthy()
    expect(screen.getByText('"sup_amerisource"')).toBeTruthy()
  })

  it("jumps to the offending step when a finding is clicked", () => {
    const { container } = render(
      <TrajectoryInspector
        trajectory={sim.trajectory}
        explanation={sim.explanation}
        idPrefix="t"
      />,
    )
    const findings = screen.getByText("Findings").closest("[data-slot=card]") as HTMLElement
    const wrongArgs = sim.explanation.grade.findings.find((f) => f.code === "tool.wrong_arguments")!
    fireEvent.click(within(findings).getByText("tool.wrong_arguments"))
    const row = container.querySelector(`#t-step-${wrongArgs.step_index}`)!
    expect(row.className).toContain("ring-2")
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled()
  })
})

describe("primitives", () => {
  it("places the point and interval on a 0–100% track", () => {
    const e: Estimate = {
      value: 0.5,
      lower: 0.25,
      upper: 0.75,
      n: 40,
      confidence: 0.95,
      method: "wilson",
    }
    const { container } = render(<EstimateBar estimate={e} />)
    const lefts = [...container.querySelectorAll<HTMLElement>("[style]")].map((x) => x.style.left)
    expect(lefts).toEqual(["25%", "50%"])
    expect(screen.getByRole("img").getAttribute("aria-label")).toContain("n=40")
  })

  it("labels verdicts in text, not colour alone", () => {
    render(<VerdictBadge verdict="pass" />)
    expect(screen.getByText("pass")).toBeTruthy()
  })
})
