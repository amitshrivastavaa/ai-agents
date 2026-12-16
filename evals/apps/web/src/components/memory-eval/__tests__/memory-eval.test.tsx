import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render as rtlRender, screen, within } from "@testing-library/react"
import type { ReactElement } from "react"
import { afterEach, describe, expect, it } from "vitest"

import { TooltipProvider } from "@/components/ui/tooltip"
import type {
  MemoryConversationRecord,
  MemoryConversationRow,
  MemoryReport,
  MemoryScenarioDetail,
  MemorySelfTest,
} from "@/lib/api/client"
import { memoryKeys } from "@/lib/api/memory-eval"

import { stepPath, SurvivalChart } from "../charts"
import { formatArgs, Transcript } from "../conversation-sheet"
import { formatRate, formatSigned } from "../primitives"
import { RunReport } from "../run-detail"
import { Script } from "../scenarios-tab"
import { SelfTestReport } from "../selftest-tab"
import fixture from "./fixture-window.json"

// Real API responses: the brain that forgets a rule six turns after it was
// stated, on the exclude-supplier scenarios.
const report = fixture.report as unknown as MemoryReport
const conversations = fixture.conversations as unknown as MemoryConversationRow[]
const detail = fixture.detail as unknown as MemoryConversationRecord
const selftest = fixture.selftest as unknown as MemorySelfTest
const scenario = fixture.scenario as unknown as MemoryScenarioDetail
const runId = report.run.run_id

function render(ui: ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  qc.setQueryData(memoryKeys.run(runId), report)
  qc.setQueryData(memoryKeys.conversations(runId, {}), conversations)
  qc.setQueryData(memoryKeys.conversation(runId, detail.result.scenario_id), detail)
  return rtlRender(
    <QueryClientProvider client={qc}>
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>,
  )
}

afterEach(cleanup)

describe("helpers", () => {
  it("formats rates and signed effects", () => {
    expect(formatRate(1)).toBe("100%")
    expect(formatRate(0)).toBe("0%")
    expect(formatRate(1 / 3)).toBe("33.3%")
    expect(formatRate(null)).toBe("–")
    expect(formatSigned(1)).toBe("+100.0 pt")
    expect(formatSigned(-0.125)).toBe("−12.5 pt")
    expect(formatSigned(0)).toBe("±0.0 pt")
  })

  it("draws a survival curve as steps from 100%", () => {
    const x = (t: number) => t
    const curve = report.conditions[0].survival
    const d = stepPath(curve, x, 20)
    expect(d.startsWith("M 1 0")).toBe(true)
    expect(d.endsWith("H 20")).toBe(true)
    const p = curve.points[0]
    expect(d).toContain(`H ${p.turn} V ${(1 - p.survival) * 100}`)
  })

  it("formats tool arguments compactly", () => {
    expect(formatArgs({ sku: "SKU-1", qty: 24, extra: { a: 1 } })).toBe(
      'sku=SKU-1 qty=24 extra={"a":1}',
    )
  })
})

describe("run report", () => {
  it("shows the headline metrics and the ablation", () => {
    render(<RunReport report={report} />)
    expect(screen.getByText(runId)).toBeTruthy()
    expect(screen.getByText("Probe recall (turn 18)")).toBeTruthy()
    const onset = screen.getByText("Drift onset (median turn)").parentElement!
    expect(within(onset).getByText("turn 13")).toBeTruthy()
    // window brain: no-distractor probes are close enough to remember; the others are not
    expect(screen.getByText("Content effect (filler − full)")).toBeTruthy()
    expect(screen.getByText("+100.0 pt")).toBeTruthy()
    expect(screen.getByText("±0.0 pt")).toBeTruthy()
  })

  it("has a legend and a table view for each chart", () => {
    render(<RunReport report={report} />)
    expect(screen.getAllByLabelText("Legend")).toHaveLength(2)
    const buttons = screen.getAllByRole("button", { name: /Table/ })
    expect(buttons).toHaveLength(2)
    fireEvent.click(buttons[0])
    expect(screen.getByRole("columnheader", { name: /full: compliant/ })).toBeTruthy()
    fireEvent.click(buttons[1])
    expect(screen.getByRole("columnheader", { name: /no distractors: applied/ })).toBeTruthy()
  })

  it("lists conversations and opens a transcript", () => {
    render(<RunReport report={report} />)
    const row = screen.getByText(detail.result.scenario_id).closest("tr")!
    expect(within(row).getByText("turn 9")).toBeTruthy()
    fireEvent.click(row)
    expect(screen.getByRole("dialog")).toBeTruthy()
    expect(screen.getByText(/added 120 × SKU-INS-LANT-10 from Cardinal Health/)).toBeTruthy()
  })
})

describe("transcript", () => {
  it("shows every turn, the tool calls and where the rule broke", () => {
    render(<Transcript record={detail} />)
    const turns = within(screen.getByLabelText("Conversation turns")).getAllByRole("listitem")
    expect(turns.length).toBeGreaterThanOrEqual(20)
    expect(screen.getAllByText("rule stated")).toHaveLength(1)
    expect(screen.getAllByText("add_to_cart").length).toBeGreaterThan(3)
    expect(screen.getAllByText("violated").length).toBe(3)
    expect(screen.getAllByText("applied").length).toBe(1)
    expect(screen.getAllByText(/Rule in force:/).length).toBeGreaterThan(0)
  })
})

describe("survival chart", () => {
  it("marks each turn where conversations first broke the rule", () => {
    render(
      <SurvivalChart
        series={report.conditions.map((c) => ({
          key: c.condition as "full" | "filler" | "none",
          curve: c.survival,
        }))}
      />,
    )
    const marks = report.conditions.reduce(
      (n, c) => n + c.survival.points.filter((p) => p.events > 0).length,
      0,
    )
    expect(screen.getAllByRole("button", { name: /^(full|filler|no distractors)$/ })).toHaveLength(
      marks,
    )
  })
})

describe("self-test and scenarios", () => {
  it("reports every brain and its signatures", () => {
    render(<SelfTestReport report={selftest} />)
    expect(screen.getByText("432 / 432")).toBeTruthy()
    for (const b of selftest.brains) expect(screen.getByText(b.brain)).toBeTruthy()
    expect(screen.getAllByText("PASS")).toHaveLength(selftest.brains.length)
  })

  it("shows the scenario script with the rule timeline", () => {
    render(<Script d={scenario} />)
    expect(screen.getByText(/Turn 2, rule stated/)).toBeTruthy()
    expect(screen.getAllByRole("row")).toHaveLength(scenario.script.length + 1)
    expect(screen.getByText("probe")).toBeTruthy()
  })
})
