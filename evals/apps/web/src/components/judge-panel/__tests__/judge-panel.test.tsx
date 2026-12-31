import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render as rtlRender, screen, within } from "@testing-library/react"
import type { ReactElement } from "react"
import { afterEach, describe, expect, it } from "vitest"

import { TooltipProvider } from "@/components/ui/tooltip"
import type {
  JpCellPage,
  JpItemDetail,
  JpOverview,
  JpPairPage,
  JpQueuePage,
  JpRun,
  JpSelfTest,
} from "@/lib/api/client"
import { panelKeys } from "@/lib/api/judge-panel"

import { AblationChart, axisRange } from "../ablation-chart"
import { BiasTab } from "../bias-tab"
import { CalibrationTab } from "../calibration-tab"
import { CellsTab } from "../cells-tab"
import { niceTicks } from "../interval-chart"
import { ItemSheet } from "../item-sheet"
import { PairsTab } from "../pairs-tab"
import { fmtInterval, fmtSigned } from "../primitives"
import { QueueTab } from "../queue-tab"
import { RubricTab } from "../rubric-tab"
import { DEFAULT_REQUEST, describePlanted, RunLauncher } from "../run-launcher"
import { SelfTestTab } from "../selftest-tab"
import { SummaryTab } from "../summary-tab"
import fixture from "./fixture-run.json"

// Real API responses from the default offline run (300 originals → 500 replies,
// three simulated judges), the first page of each table, one reply's detail and
// the full planted-truth self-test.
const overview = fixture.overview as unknown as JpOverview
const run = fixture.run as unknown as JpRun
const cells = fixture.cells as unknown as JpCellPage
const queue = fixture.queue as unknown as JpQueuePage
const pairs = fixture.pairs as unknown as JpPairPage
const item = fixture.item as unknown as JpItemDetail
const selftest = fixture.selftest as unknown as JpSelfTest
const itemId = queue.rows[0].item_id

function render(ui: ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  qc.setQueryData(panelKeys.overview, overview)
  qc.setQueryData(panelKeys.run(run.id), run)
  qc.setQueryData(panelKeys.cells(run.id, { show: "wrong", split: "test", limit: 50 }), cells)
  qc.setQueryData(panelKeys.queue(run.id, { limit: 25 }), queue)
  qc.setQueryData(panelKeys.pairs(run.id, { show: "all", limit: 50 }), pairs)
  qc.setQueryData(panelKeys.item(run.id, itemId), item)
  qc.setQueryData(panelKeys.selftest, selftest)
  return rtlRender(
    <QueryClientProvider client={qc}>
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>,
  )
}

afterEach(cleanup)

describe("chart geometry", () => {
  it("produces nice ticks covering the range", () => {
    const t = niceTicks(-0.1, 0.35)
    expect(t[0]).toBeGreaterThanOrEqual(-0.1)
    expect(t[t.length - 1]).toBeLessThanOrEqual(0.35 + 1e-9)
    expect(t).toContain(0)
    expect(niceTicks(0, 1, 4)).toEqual([0, 0.25, 0.5, 0.75, 1])
  })

  it("keeps every interval and the experts' band on the κ axis", () => {
    const experts = run.ablation.find((r) => r.kappa)!.kappa!.experts_vs_experts
    const { lo, hi } = axisRange(run.ablation, experts)
    for (const r of run.ablation) {
      if (!r.kappa) continue
      expect(lo).toBeLessThanOrEqual(r.kappa.panel_vs_experts.lower)
      expect(hi).toBeGreaterThanOrEqual(r.kappa.panel_vs_experts.upper)
    }
    expect(lo).toBeLessThanOrEqual(experts.lower)
    expect(hi).toBeGreaterThanOrEqual(experts.upper)
    expect(axisRange([])).toEqual({ lo: 0, hi: 1 })
  })

  it("formats signed values and intervals", () => {
    expect(fmtSigned(0.0221)).toBe("+0.022")
    expect(fmtSigned(-0.5, 1)).toBe("−0.5")
    expect(fmtSigned(null)).toBe("—")
    expect(fmtInterval({ lower: 0.4, upper: 0.6 })).toContain("0.400")
  })
})

describe("summary", () => {
  it("states the acceptance verdict and the panel's κ against the experts'", () => {
    render(<SummaryTab run={run} />)
    expect(run.acceptance.panel_kappa_reaches_experts).toBe(true)
    expect(screen.getByText("reaches the experts")).toBeTruthy()
    const criteria = screen.getByRole("list", { name: "Acceptance criteria" })
    expect(within(criteria).getAllByRole("listitem").length).toBeGreaterThanOrEqual(3)
    const c = run.acceptance.comparison!
    expect(screen.getAllByText(c.panel_vs_experts.value.toFixed(3)).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/simulated/i).length).toBeGreaterThan(0)
  })

  it("draws every ablation row and switches to a table", () => {
    render(<AblationChart rows={run.ablation} />)
    expect(screen.getByRole("img")).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: "Show table" }))
    const table = screen.getByRole("table")
    for (const r of run.ablation) expect(within(table).getByText(r.label)).toBeTruthy()
  })
})

describe("bias and calibration", () => {
  it("shows each judge's bias report and a table view", () => {
    render(<BiasTab run={run} />)
    expect(screen.getByText("Per-judge bias report")).toBeTruthy()
    const toggles = screen.getAllByRole("button", { name: "Show table" })
    expect(toggles.length).toBeGreaterThan(0)
    fireEvent.click(toggles[0])
    expect(screen.getAllByRole("button", { name: "Show chart" })).toHaveLength(1)
    expect(screen.getAllByRole("table").length).toBeGreaterThan(0)
  })

  it("draws the selected judge's reliability diagram and score maps", () => {
    render(<CalibrationTab run={run} />)
    const first = run.judges[0].judge.label
    expect(
      screen.getByRole("img", { name: new RegExp(`Reliability diagram for ${first}`) }),
    ).toBeTruthy()
    expect(
      screen.getAllByRole("img", { name: new RegExp(`Score map for ${first}`) }).length,
    ).toBeGreaterThan(0)
    // Every judge's fitted confidence map is in the summary table.
    for (const j of run.judges) expect(screen.getAllByText(j.judge.label).length).toBeGreaterThan(0)
    fireEvent.click(screen.getByRole("button", { name: "Show tables" }))
    expect(screen.queryAllByRole("img", { name: /Reliability diagram/ })).toHaveLength(0)
  })
})

describe("review tables", () => {
  it("lists the review queue and opens a reply", () => {
    render(<QueueTab run={run} />)
    const row = screen.getByRole("row", {
      name: `Reply ${itemId}: open details`,
    })
    fireEvent.click(row)
    expect(screen.getByText("Buyer request")).toBeTruthy()
    expect(screen.getByText(item.item.item.request)).toBeTruthy()
  })

  it("lists the panel's wrong cells on the test split", () => {
    render(<CellsTab run={run} />)
    const first = cells.rows[0].cell
    expect(
      screen.getByRole("row", {
        name: `Reply ${first.item_id}, ${first.criterion}: open details`,
      }),
    ).toBeTruthy()
  })

  it("lists pairs judged in both orders", () => {
    render(<PairsTab run={run} />)
    expect(
      screen.getByRole("row", {
        name: `Pair ${pairs.rows[0].pair_id}: open reply A`,
      }),
    ).toBeTruthy()
  })

  it("shows a reply's expert and judge scores", () => {
    render(<ItemSheet run={run} itemId={itemId} onClose={() => {}} />)
    expect(screen.getByText("Scores by criterion")).toBeTruthy()
    expect(screen.getByText("Assistant reply")).toBeTruthy()
  })
})

describe("launcher, rubric and self-test", () => {
  it("defaults to the three simulated judges with the measured settings", () => {
    expect(DEFAULT_REQUEST.judges).toEqual(["sim-alpha", "sim-beta", "sim-gamma"])
    expect(DEFAULT_REQUEST.exclude_self).toBe("flagged")
    expect(DEFAULT_REQUEST.length_guard).toBe(0.2)
    render(<RunLauncher overview={overview} onStarted={() => {}} />)
    expect(screen.getByText("New panel run")).toBeTruthy()
    for (const j of overview.judges)
      expect(screen.getAllByText(j.judge.label).length).toBeGreaterThan(0)
  })

  it("describes a simulated judge's planted biases", () => {
    const beta = overview.judges.find((j) => j.judge.id === "sim-beta")!
    const text = describePlanted(beta.planted!)
    expect(text).toContain("first-slot bonus")
    expect(text).toContain("length +")
    expect(text).toContain("lenient")
  })

  it("lists every rubric criterion", () => {
    render(<RubricTab rubric={overview.rubric} />)
    for (const c of overview.rubric.criteria)
      expect(screen.getAllByText(c.question).length).toBeGreaterThan(0)
  })

  it("shows every self-test check passing", () => {
    render(<SelfTestTab />)
    expect(selftest.passed).toBe(true)
    for (const c of selftest.checks) expect(screen.getByText(c.name)).toBeTruthy()
  })
})
