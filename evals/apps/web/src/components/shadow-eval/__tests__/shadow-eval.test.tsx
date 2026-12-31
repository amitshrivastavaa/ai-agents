import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render as rtlRender, screen, within } from "@testing-library/react"
import type { ReactElement } from "react"
import { afterEach, describe, expect, it } from "vitest"

import { TooltipProvider } from "@/components/ui/tooltip"
import type {
  ShCalibration,
  ShExample,
  ShExperiment,
  ShExperimentSummary,
  ShOverview,
  ShPairPage,
  ShSelfTest,
} from "@/lib/api/client"
import { shadowKeys } from "@/lib/api/shadow-eval"

import { CalibrationTab, CurveChart, endLabels } from "../calibration-tab"
import { DEFAULT_REQUEST, ExperimentLauncher } from "../experiment-launcher"
import { estimateDomain, MonitorChart, nearest, niceTicks, referenceLine } from "../monitor-chart"
import { MonitorTab, VerdictBanner } from "../monitor-tab"
import { cartTotal, PairSheet } from "../pair-sheet"
import { PairsTab } from "../pairs-tab"
import { fmtE, fmtPts, nullHypothesis } from "../primitives"
import { SelfTestTab } from "../selftest-tab"
import { SetupTab } from "../setup-tab"
import fixture from "./fixture-experiment.json"

// Real API responses: a 40,000-request experiment with the regressed candidate in
// shadow (10% of sessions), its first page of disagreements, the stored trajectories
// of one of them, a 300-replicate calibration study and the full self-test.
const overview = fixture.overview as unknown as ShOverview
const experiments = fixture.experiments as unknown as ShExperimentSummary[]
const exp = fixture.experiment as unknown as ShExperiment
const pairs = fixture.pairs as unknown as ShPairPage
const example = fixture.example as unknown as ShExample
const calibration = fixture.calibration as unknown as ShCalibration
const selftest = fixture.selftest as unknown as ShSelfTest

function render(ui: ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  qc.setQueryData(shadowKeys.pairs(exp.id, { outcome: "disagree", limit: 50 }), pairs)
  qc.setQueryData(shadowKeys.example(exp.id, example.index), example)
  qc.setQueryData(shadowKeys.calibration, calibration)
  qc.setQueryData(shadowKeys.selftest, selftest)
  return rtlRender(
    <QueryClientProvider client={qc}>
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>,
  )
}

afterEach(cleanup)

const quality = exp.monitors.find((m) => m.config.metric === "quality")!

describe("chart geometry", () => {
  it("produces nice ticks covering the range", () => {
    const t = niceTicks(-0.06, 0.012)
    expect(t[0]).toBeGreaterThanOrEqual(-0.06)
    expect(t[t.length - 1]).toBeLessThanOrEqual(0.012 + 1e-9)
    expect(t).toContain(0)
    expect(niceTicks(0, 4776, 5).every((v) => Number.isInteger(v))).toBe(true)
  })

  it("keeps the reference line in the estimate's range", () => {
    const ref = referenceLine(quality)
    expect(ref).toBe(-0) // no margin: the no-regression line is Δ = 0
    const [lo, hi] = estimateDomain(quality, ref)
    expect(lo).toBeLessThan(ref)
    expect(hi).toBeGreaterThan(ref)
    const last = quality.history[quality.history.length - 1]
    expect(lo).toBeLessThanOrEqual(last.lower)
    expect(hi).toBeGreaterThanOrEqual(last.upper)
  })

  it("finds the history point nearest to a pair", () => {
    const h = quality.history
    expect(nearest(h, 0)).toBe(0)
    expect(nearest(h, h[h.length - 1].n + 1000)).toBe(h.length - 1)
    const mid = Math.floor(h.length / 2)
    expect(nearest(h, h[mid].n)).toBe(mid)
  })

  it("nudges end labels apart, highest first", () => {
    const y = (v: number) => (1 - v) * 100
    const out = endLabels(
      [
        { m: "a", v: 0.5 },
        { m: "b", v: 0.51 },
        { m: "c", v: 0.1 },
      ],
      y,
    )
    expect(out.map((o) => o.m)).toEqual(["b", "a", "c"])
    for (let i = 1; i < out.length; i++)
      expect(out[i].top - out[i - 1].top).toBeGreaterThanOrEqual(7)
  })

  it("keeps end labels inside the plot when several lines finish at zero", () => {
    const y = (v: number) => (1 - v) * 100
    const out = endLabels(
      [
        { m: "a", v: 0.01 },
        { m: "b", v: 0.003 },
        { m: "c", v: 0 },
      ],
      y,
    )
    expect(Math.max(...out.map((o) => o.top))).toBeLessThanOrEqual(100)
    for (let i = 1; i < out.length; i++)
      expect(out[i].top - out[i - 1].top).toBeGreaterThanOrEqual(7)
  })
})

describe("formatting", () => {
  it("formats deltas, e-values and hypotheses", () => {
    expect(fmtPts(-0.0295)).toBe("−2.95 pts")
    expect(fmtPts(0.01)).toBe("+1.00 pts")
    expect(fmtE(-1)).toBe("≤ 1")
    expect(fmtE(Math.log10(50))).toBe("50")
    expect(fmtE(4.2)).toBe("10^4.2")
    expect(nullHypothesis(quality.config)).toMatch(/worse/)
    const latency = exp.monitors.find((m) => m.config.metric === "latency")!
    expect(nullHypothesis(latency.config)).toMatch(/10% worse/)
  })

  it("sums a cart", () => {
    expect(cartTotal([{ sku: "x", qty: 2, supplier_id: "s", unit_price: 1.25 }])).toBe(2.5)
  })
})

describe("monitor", () => {
  it("blocks the regressed candidate with a verdict banner", () => {
    render(<VerdictBanner exp={exp} />)
    expect(screen.getByText(/Block: task success regressed/)).toBeTruthy()
    expect(screen.getAllByText("block").length).toBeGreaterThan(0)
  })

  it("shows a card per monitor and the selected metric's two charts", () => {
    render(<MonitorTab exp={exp} />)
    for (const m of exp.monitors)
      expect(screen.getAllByText(m.config.label).length).toBeGreaterThan(0)
    const imgs = screen.getAllByRole("img")
    expect(imgs.some((i) => /confidence sequence/.test(i.getAttribute("aria-label") ?? ""))).toBe(
      true,
    )
    expect(imgs.some((i) => /e-value/.test(i.getAttribute("aria-label") ?? ""))).toBe(true)
    expect(screen.getByText(/Offline replay/)).toBeTruthy()
    expect(screen.getAllByText(/simulated/).length).toBeGreaterThan(0)
    // the alert is listed with its pair
    const alert = exp.alerts[0]
    expect(
      screen.getAllByText(new RegExp(`pair ${alert.pair_index.toLocaleString("en-US")}`)).length,
    ).toBeGreaterThan(0)
  })

  it("switches the detailed metric", () => {
    render(<MonitorTab exp={exp} />)
    fireEvent.click(screen.getByRole("button", { name: /Latency/ }))
    const imgs = screen.getAllByRole("img")
    expect(imgs.some((i) => /^Latency:/.test(i.getAttribute("aria-label") ?? ""))).toBe(true)
  })

  it("has a table view with the full history", () => {
    render(<MonitorChart state={quality} />)
    fireEvent.click(screen.getByRole("button", { name: /Table/ }))
    const rows = screen.getAllByRole("row")
    expect(rows.length).toBe(quality.history.length + 1)
    expect(screen.getByText(/\(alert\)/)).toBeTruthy()
  })

  it("shows a crosshair readout on hover", () => {
    render(<MonitorChart state={quality} />)
    const plot = screen.getAllByRole("img")[0]
    fireEvent.pointerMove(plot, { clientX: 10, clientY: 10 })
    expect(screen.getByRole("status").textContent).toMatch(/pair/)
    fireEvent.pointerLeave(plot)
    expect(screen.queryByRole("status")).toBeNull()
  })
})

describe("pairs", () => {
  it("lists disagreements without personal data", () => {
    render(<PairsTab exp={exp} />)
    const rows = screen.getAllByRole("row")
    expect(rows.length).toBe(pairs.rows.length + 1)
    const text = document.body.textContent ?? ""
    expect(text).not.toMatch(/@[a-z0-9-]+\.example/i)
    expect(screen.getAllByText(/shadow (better|worse)/).length).toBeGreaterThan(0)
  })

  it("opens a pair with both arms and stored trajectories", () => {
    const pair = pairs.rows.find((p) => p.index === example.index)!
    render(<PairSheet experimentId={exp.id} pair={pair} onClose={() => {}} />)
    const prod = screen.getByRole("region", { name: "Production" })
    const shadow = screen.getByRole("region", { name: "Shadow" })
    expect(within(prod).getByText(pair.prod.version)).toBeTruthy()
    expect(within(shadow).getByText(pair.shadow.version)).toBeTruthy()
    expect(screen.getByRole("region", { name: "Production trajectory" })).toBeTruthy()
    expect(screen.getByRole("region", { name: "Shadow trajectory" })).toBeTruthy()
  })
})

describe("setup", () => {
  it("reports routing, isolation, judge and planted truth", () => {
    render(<SetupTab exp={exp} overview={overview} />)
    expect(screen.getByText("Routing")).toBeTruthy()
    expect(screen.getByText("Production writes by shadow runs")).toBeTruthy()
    expect(screen.getByText(/Planted truth/)).toBeTruthy()
    expect(screen.getByText("wrong_supplier")).toBeTruthy()
    for (const v of overview.versions)
      expect(screen.getAllByText(new RegExp(v.id)).length).toBeGreaterThan(0)
  })
})

describe("calibration", () => {
  it("shows naive peeking above α and betting within it", () => {
    render(<CalibrationTab experiments={experiments} />)
    const bet = calibration.methods.find((m) => m.method === "betting")!
    const naive = calibration.methods.find((m) => m.method === "naive_peeking")!
    expect(bet.false_alarm.value).toBeLessThanOrEqual(calibration.spec.alpha)
    expect(naive.false_alarm.value).toBeGreaterThan(calibration.spec.alpha)
    expect(screen.getAllByRole("img").length).toBe(2)
    expect(screen.getByRole("table")).toBeTruthy()
  })

  it("labels every curve", () => {
    render(
      <TooltipProvider>
        <CurveChart
          title="A/A"
          curves={calibration.curves}
          suffix=""
          nPairs={calibration.spec.n_pairs}
          reference={calibration.spec.alpha}
          referenceLabel="α"
        />
      </TooltipProvider>,
    )
    const label = screen.getByRole("img").getAttribute("aria-label") ?? ""
    for (const m of ["betting", "mSPRT", "naive peeking", "fixed horizon"])
      expect(label).toContain(m)
  })
})

describe("self-test and launcher", () => {
  it("lists every check", () => {
    render(<SelfTestTab />)
    for (const c of selftest.checks) expect(screen.getByText(c.name)).toBeTruthy()
    expect(
      screen.getByText(`${selftest.checks.length}/${selftest.checks.length} checks passed`, {
        exact: false,
      }),
    ).toBeTruthy()
  })

  it("offers every candidate but production", () => {
    render(<ExperimentLauncher overview={overview} onStarted={() => {}} />)
    expect(screen.getByRole("combobox", { name: "Candidate" })).toBeTruthy()
    expect(DEFAULT_REQUEST.prod_version).toBe(overview.prod_version)
    expect(screen.getByRole("button", { name: /Run experiment/ })).toBeTruthy()
  })
})
