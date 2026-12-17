import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render as rtlRender, screen, within } from "@testing-library/react"
import type { ReactElement } from "react"
import { afterEach, describe, expect, it } from "vitest"

import { TooltipProvider } from "@/components/ui/tooltip"
import type { FpCasePage, FpOverview, FpSelection, FpSelfTest, FpSweepView } from "@/lib/api/client"
import { finopsKeys } from "@/lib/api/finops-pareto"

import { CasesTab } from "../cases-tab"
import { ConfigsTab } from "../configs-tab"
import { CostModelTab } from "../cost-model-tab"
import { FrontierTab, SelectionVerdict } from "../frontier-tab"
import { chartDomain, frontierPath, ParetoChart, placeLabels } from "../pareto-chart"
import { fmtCost } from "../primitives"
import { SelfTestTab } from "../selftest-tab"
import { parseConfigs, SweepLauncher } from "../sweep-launcher"
import fixture from "./fixture-sweep.json"

// Real API responses: the default simulated sweep (300 cases, seed 7), its first page
// of cases on which configs disagree, a re-selection at 97%, and a full self-test.
const overview = fixture.overview as unknown as FpOverview
const sweep = fixture.sweep as unknown as FpSweepView
const cases = fixture.cases as unknown as FpCasePage
const strict = fixture.strict as unknown as FpSelection
const selftest = fixture.selftest as unknown as FpSelfTest

function render(ui: ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  qc.setQueryData(finopsKeys.cases(sweep.id, { show: "split", offset: 0, limit: 50 }), cases)
  qc.setQueryData(finopsKeys.selftest, selftest)
  return rtlRender(
    <QueryClientProvider client={qc}>
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>,
  )
}

afterEach(cleanup)

const sel = sweep.selection

describe("chart geometry", () => {
  it("maps cost on a log axis and covers every interval and the target", () => {
    const dom = chartDomain(sweep.configs, sel.target)
    for (const c of sweep.configs) {
      const e = c.estimates
      expect(dom.x(e.cost_per_task.lower)).toBeGreaterThanOrEqual(0)
      expect(dom.x(e.cost_per_task.upper)).toBeLessThanOrEqual(100)
      expect(dom.y(e.accuracy.lower)).toBeLessThanOrEqual(100)
    }
    expect(dom.y(1)).toBe(0)
    expect(dom.yMin).toBeLessThan(sel.target)
    // Equal ratios are equal distances on a log axis.
    expect(dom.x(0.002) - dom.x(0.001)).toBeCloseTo(dom.x(0.02) - dom.x(0.01), 6)
    expect(dom.xTicks.length).toBeGreaterThan(2)
  })

  it("draws the frontier as a post step", () => {
    expect(frontierPath([])).toBe("")
    expect(
      frontierPath([
        { x: 10, y: 80 },
        { x: 50, y: 20 },
      ]),
    ).toBe("M 10 80 H 50 V 20")
  })

  it("places labels without overlaps", () => {
    const marks = [0, 1, 2, 3].map((i) => ({
      id: `c${i}`,
      text: `config-${i}`,
      px: 100 + i * 20,
      py: 100,
      onFrontier: true,
    }))
    const boxes = placeLabels(marks, 600)
    for (let i = 0; i < boxes.length; i++)
      for (let j = i + 1; j < boxes.length; j++) {
        const a = boxes[i]!
        const b = boxes[j]!
        const overlap =
          a.left < b.left + b.width &&
          b.left < a.left + a.width &&
          a.top < b.top + 16 &&
          b.top < a.top + 16
        expect(overlap).toBe(false)
      }
  })

  it("formats sub-cent costs with three significant digits", () => {
    expect(fmtCost(0.000183)).toBe("$0.000183")
    expect(fmtCost(null)).toBe("—")
  })
})

describe("pareto chart", () => {
  it("draws one labelled, described point per config", () => {
    render(
      <ParetoChart
        configs={sweep.configs}
        band={sweep.band}
        selection={sel}
        confidence={sweep.confidence}
      />,
    )
    const chart = screen.getByRole("img")
    expect(chart.getAttribute("aria-label")).toContain(`Selected at a 95% target: ${sel.chosen}`)
    for (const c of sweep.configs) {
      const point = within(chart).getByRole("button", { name: new RegExp(`^${c.config.id}:`) })
      const name = point.getAttribute("aria-label")!
      if (c.on_frontier) expect(name).toContain("on the frontier")
      else expect(name).toContain("dominated by")
    }
    expect(screen.getByRole("button", { name: /^large-low:.*selected/ })).toBeTruthy()
    expect(screen.getByRole("list", { name: "Legend" })).toBeTruthy()
  })

  it("has a table view with the same configs, cheapest first", () => {
    render(
      <ParetoChart
        configs={sweep.configs}
        band={sweep.band}
        selection={sel}
        confidence={sweep.confidence}
      />,
    )
    const toggle = screen.getByRole("button", { name: /Table/ })
    fireEvent.click(toggle)
    expect(toggle.getAttribute("aria-pressed")).toBe("true")
    const rows = screen.getAllByRole("row").slice(1)
    const ids = rows.map((r) => within(r).getAllByRole("cell")[0]!.textContent)
    const byCost = [...sweep.configs]
      .sort((a, b) => a.estimates.cost_per_task.value - b.estimates.cost_per_task.value)
      .map((c) => c.config.id)
    expect(ids).toEqual(byCost)
  })
})

describe("frontier tab", () => {
  it("labels a simulated sweep and shows the CI-safe choice beside the naive one", () => {
    render(<FrontierTab sweep={sweep} />)
    expect(sweep.simulated).toBe(true)
    expect(screen.getByText("Simulated sweep: not real model results")).toBeTruthy()
    expect(screen.getByText(`Use ${sel.chosen}`)).toBeTruthy()
    expect(sel.naive_is_unsafe).toBe(true)
    expect(screen.getByText(`Point-estimate selection would pick ${sel.naive_choice}`)).toBeTruthy()
    for (const f of ["frontier.csv", "frontier.json", "cases.csv", "frontier.png"]) {
      const link = screen.getByRole("link", { name: f })
      expect(link.getAttribute("href")).toBe(`/api/v1/finops-pareto/sweeps/${sweep.id}/${f}`)
    }
    expect(screen.getByText("reconciled")).toBeTruthy()
  })

  it("explains an unattainable target and how many cases would settle it", () => {
    render(<SelectionVerdict selection={strict} sweep={sweep} />)
    expect(strict.chosen).toBeNull()
    expect(screen.getByText("No config provably reaches 97%")).toBeTruthy()
    const pending = strict.rejections.filter(
      (r) => r.reason === "lower_bound_below_target" && r.cases_needed,
    )
    expect(pending.length).toBeGreaterThan(0)
    for (const r of pending) {
      expect(screen.getByText(r.cases_needed!.toLocaleString())).toBeTruthy()
    }
  })
})

describe("configs tab", () => {
  it("lists every config and opens its bill reconciliation", () => {
    render(<ConfigsTab sweep={sweep} />)
    expect(screen.getAllByText("reconciled")).toHaveLength(sweep.configs.length)
    const target = sweep.configs.find((c) => c.config.id === sel.chosen)!
    fireEvent.click(screen.getByText(target.spec).closest("tr")!)
    const sheet = screen.getByRole("dialog")
    expect(within(sheet).getByText("Cost reconciliation")).toBeTruthy()
    expect(
      within(sheet).getAllByText(`$${target.reconciliation.reported_usd.toFixed(6)}`).length,
    ).toBeGreaterThanOrEqual(2)
    for (const stratum of Object.keys(target.slices)) {
      expect(within(sheet).getByText(stratum)).toBeTruthy()
    }
  })
})

describe("cases tab", () => {
  it("shows paired outcomes for cases on which configs disagree", () => {
    render(<CasesTab sweep={sweep} />)
    expect(screen.getByText(`1–${Math.min(50, cases.total)} of ${cases.total}`)).toBeTruthy()
    const first = cases.rows[0]!
    const row = screen.getByText(first.case_id).closest("tr")!
    for (const [id, cell] of Object.entries(first.outcomes)) {
      const label = cell.failure ? id : cell.correct ? `${id}: correct` : `${id}: wrong`
      expect(within(row).getByLabelText(new RegExp(`^${label}`))).toBeTruthy()
    }
    expect(cases.rows.every((r) => r.split)).toBe(true)
  })
})

describe("cost model and self-test", () => {
  it("shows the price book and labels the simulation as assumptions", () => {
    render(<CostModelTab overview={overview} />)
    for (const p of overview.prices) expect(screen.getAllByText(p.model).length).toBeGreaterThan(0)
    expect(screen.getByText(/They are not measurements of any model/)).toBeTruthy()
  })

  it("reports every self-test check", () => {
    render(<SelfTestTab />)
    expect(selftest.passed).toBe(true)
    expect(
      screen.getByText(
        new RegExp(`${selftest.checks.length}/${selftest.checks.length} checks passed`),
      ),
    ).toBeTruthy()
    for (const c of selftest.checks) expect(screen.getByText(c.name)).toBeTruthy()
  })
})

describe("sweep launcher", () => {
  it("validates pasted configs before running", () => {
    expect(parseConfigs("")).toMatch(/paste/)
    expect(parseConfigs("{")).toMatch(/not valid JSON/)
    expect(parseConfigs("[]")).toMatch(/non-empty/)
    expect(parseConfigs('[{"id":"a"}]')).toMatch(/"label" is required/)
    render(<SweepLauncher overview={overview} onStarted={() => {}} />)
    for (const c of overview.default_configs) expect(screen.getByText(c.config.id)).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: "edit configs" }))
    const box = screen.getByLabelText("Configs as JSON")
    fireEvent.change(box, { target: { value: "not json" } })
    expect(screen.getByText(/not valid JSON/)).toBeTruthy()
    expect(screen.getByRole("button", { name: /Run sweep/ }).hasAttribute("disabled")).toBe(true)
  })
})
