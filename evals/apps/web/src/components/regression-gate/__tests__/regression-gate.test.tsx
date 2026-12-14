import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render as rtlRender, screen, within } from "@testing-library/react"
import type { ReactElement } from "react"
import { afterEach, describe, expect, it } from "vitest"

import { TooltipProvider } from "@/components/ui/tooltip"
import type {
  CheckCaseRow,
  GateReport,
  GateSelfTest,
  MetricComparison,
  MutationOut,
} from "@/lib/api/client"
import { gateKeys } from "@/lib/api/regression-gate"

import { CheckReport } from "../checks-tab"
import { DeltaBar, formatP, formatPp, ReasonList } from "../primitives"
import { MutationMatrix } from "../selftest-tab"
import fixture from "./fixture-moq-check.json"

// Real API responses for the self-test's "MOQ off by one" pull request (blocked).
const report = fixture.report as unknown as GateReport
const cases = fixture.cases as unknown as CheckCaseRow[]
const mutations = fixture.mutations as unknown as MutationOut[]
const selftest = fixture.selftest as unknown as GateSelfTest

function render(ui: ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  // Seed the case list so the table renders without a network round trip.
  qc.setQueryData(gateKeys.cases(report.check_id, "changed"), cases)
  return rtlRender(
    <QueryClientProvider client={qc}>
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>,
  )
}

afterEach(cleanup)

describe("formatting", () => {
  it("formats signed percentage points", () => {
    expect(formatPp(-0.118)).toBe("−11.8 pp")
    expect(formatPp(0.02)).toBe("+2.0 pp")
    expect(formatPp(-0.0001)).toBe("0.0 pp")
  })

  it("formats p-values at the resolution of the test", () => {
    expect(formatP(0)).toBe("<1e-4")
    expect(formatP(0.0421)).toBe("0.042")
    expect(formatP(0.00012)).toBe("1.2e-4")
    expect(formatP(1)).toBe("1")
  })
})

describe("DeltaBar", () => {
  const metric = (delta: number): MetricComparison =>
    ({
      ...report.comparison.metrics[0],
      delta,
      delta_lower: delta - 0.01,
      delta_upper: delta + 0.01,
    }) as MetricComparison

  it("marks the limit and colours a breach", () => {
    const { container } = render(<DeltaBar metric={metric(-0.05)} limit={0.02} />)
    expect(screen.getByTestId("delta-limit")).toBeTruthy()
    expect(container.querySelector(".bg-status-critical")).toBeTruthy()
    expect(screen.getByRole("img").getAttribute("aria-label")).toContain("limit −2.0 pp")
  })

  it("does not colour a drop inside the limit, including exactly at it", () => {
    const { container } = render(<DeltaBar metric={metric(-0.02)} limit={0.02} />)
    expect(container.querySelector(".bg-status-critical")).toBeNull()
  })
})

describe("ReasonList", () => {
  it("lists blocking reasons first", () => {
    render(
      <ReasonList
        reasons={[
          { rule: "flaky", level: "warn", message: "1 flaky" },
          { rule: "coverage", level: "block", message: "too many unreplayable" },
        ]}
      />,
    )
    const items = screen.getAllByRole("listitem")
    expect(items[0].textContent).toContain("coverage")
    expect(items[1].textContent).toContain("flaky")
  })
})

describe("CheckReport", () => {
  it("renders the blocked decision, every rule that fired, and the metric table", () => {
    render(<CheckReport report={report} />)
    expect(screen.getAllByText("blocked").length).toBeGreaterThan(0)
    expect(screen.getByText(report.headline)).toBeTruthy()
    for (const rule of new Set(report.reasons.map((r) => r.rule)))
      expect(screen.getAllByText(rule).length).toBeGreaterThan(0)
    expect(screen.getByText("tool call accuracy")).toBeTruthy()
    expect(screen.getAllByText("−11.8 pp").length).toBeGreaterThan(0)
  })

  it("lists regressed cases first, flags critical ones, and shows drift", () => {
    render(<CheckReport report={report} />)
    const caseCard = screen
      .getByText(/Click a case to compare/)
      .closest("[data-slot=card]") as HTMLElement
    const rows = within(caseCard).getAllByRole("row").slice(1)
    expect(rows).toHaveLength(cases.length)
    expect(within(rows[0]).getByText("regressed")).toBeTruthy()
    expect(within(rows[0]).getByText("critical")).toBeTruthy()
    expect(screen.getByText("Replay drift")).toBeTruthy()
    expect(screen.getAllByText("tool_result").length).toBeGreaterThan(0)
  })

  it("switches the case filter", () => {
    render(<CheckReport report={report} />)
    fireEvent.mouseDown(screen.getByRole("tab", { name: "Regressed" }))
    expect(screen.getByRole("tab", { name: "Regressed" }).getAttribute("data-state")).toBe("active")
  })
})

describe("MutationMatrix", () => {
  it("shows every labelled PR with the gate's actual decision and a judgement", () => {
    const results = new Map(selftest.results.map((r) => [r.mutation_id, r]))
    render(<MutationMatrix mutations={mutations} results={results} />)
    const rows = screen.getAllByRole("row").slice(1)
    expect(rows).toHaveLength(mutations.length)
    expect(screen.getAllByLabelText("correct")).toHaveLength(selftest.results.length)
    const loop = rows.find((r) => r.textContent?.includes("loop_budget"))!
    expect(within(loop).getAllByText("blocked")).toHaveLength(2)
  })

  it("shows expectations when the self-test has not run", () => {
    render(<MutationMatrix mutations={mutations} results={new Map()} />)
    expect(screen.getAllByText("not run")).toHaveLength(mutations.length)
  })
})
