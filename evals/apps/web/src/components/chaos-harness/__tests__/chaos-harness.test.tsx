import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render as rtlRender, screen, within } from "@testing-library/react"
import type { ReactElement } from "react"
import { afterEach, describe, expect, it } from "vitest"

import { TooltipProvider } from "@/components/ui/tooltip"
import type {
  ChaosCaseDetail,
  ChaosCaseRow,
  ChaosClient,
  ChaosReport,
  ChaosSelfTest,
  FaultPlan,
  RequestRecord,
} from "@/lib/api/client"
import { chaosKeys } from "@/lib/api/chaos-harness"

import { describeRule, policyDiff } from "../catalogue-tab"
import { formatSeconds } from "../primitives"
import { RequestTimeline, requestFailed } from "../request-timeline"
import { RunDetail } from "../run-detail"
import { SelfTestReport } from "../selftest-tab"
import fixture from "./fixture-lossy-writes.json"

// Real API responses: a client that retries writes without idempotency keys,
// on the lossy-writes profile (every case duplicates an order line).
const report = fixture.report as unknown as ChaosReport
const cases = fixture.cases as unknown as ChaosCaseRow[]
const detail = fixture.detail as unknown as ChaosCaseDetail
const selftest = fixture.selftest as unknown as ChaosSelfTest
const runId = report.run.run_id

function render(ui: ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  qc.setQueryData(chaosKeys.run(runId), report)
  qc.setQueryData(chaosKeys.cases(runId, {}), cases)
  qc.setQueryData(chaosKeys.case(runId, detail.case_id), detail)
  return rtlRender(
    <QueryClientProvider client={qc}>
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>,
  )
}

afterEach(cleanup)

describe("formatting and helpers", () => {
  it("formats virtual seconds", () => {
    expect(formatSeconds(0.0204)).toBe("20 ms")
    expect(formatSeconds(2.5)).toBe("2.50 s")
    expect(formatSeconds(120)).toBe("120 s")
  })

  it("treats a 404 as an answer and faults as failures", () => {
    const base = detail.chaos.requests![0]
    const r = (over: Partial<RequestRecord>): RequestRecord => ({ ...base, ...over })
    expect(requestFailed(r({ outcome: "response", status: 200, fault: null }))).toBe(false)
    expect(requestFailed(r({ outcome: "response", status: 404, fault: null }))).toBe(false)
    expect(requestFailed(r({ outcome: "response", status: 503, fault: "http_503" }))).toBe(true)
    expect(requestFailed(r({ outcome: "timeout", status: null }))).toBe(true)
    expect(requestFailed(r({ outcome: "response", status: 200, fault: "schema_drift" }))).toBe(true)
  })

  it("describes each kind of fault rule in plain words", () => {
    const rules: NonNullable<FaultPlan["rules"]> = [
      { type: "transient", endpoints: ["*"], rate: 0.3, mix: { http_503: 2 }, max_consecutive: 2 },
      {
        type: "window",
        endpoints: ["carts.*"],
        fault: "http_429",
        start_s: 0,
        duration_s: 3,
        retry_after: true,
      },
      {
        type: "persistent",
        endpoints: ["catalog.search"],
        fault: "partial_page",
        retry_after_s: null,
      },
    ]
    expect(rules.map(describeRule)).toEqual([
      "30% of requests to * fail (http_503 2), at most 2 in a row",
      "http_429 on carts.* from 0s to 3s with Retry-After",
      "partial_page on every request to catalog.search",
    ])
  })

  it("lists only the policy fields a client changes", () => {
    const ref = { id: "resilient", policy: { max_attempts: 4, jitter: "equal" } } as ChaosClient
    const bad = { id: "no_retry", policy: { max_attempts: 1, jitter: "equal" } } as ChaosClient
    expect(policyDiff(bad, ref)).toEqual(["max_attempts=1"])
    expect(policyDiff(ref, ref)).toEqual([])
  })
})

describe("RequestTimeline", () => {
  it("draws one bar per request and labels failures without relying on colour", () => {
    const requests = detail.chaos.requests!
    rtlRender(
      <TooltipProvider>
        <RequestTimeline requests={requests} span={detail.chaos.elapsed_s} />
      </TooltipProvider>,
    )
    const bars = screen.queryAllByTestId("request-bar")
    expect(bars).toHaveLength(requests.length)
    const failed = bars.filter((b) => b.getAttribute("data-failed") === "true")
    expect(failed.length).toBe(requests.filter(requestFailed).length)
    expect(failed.length).toBeGreaterThan(0)
    for (const b of bars) expect(b.getAttribute("aria-label")).toMatch(/^request \d+: /)
  })
})

describe("RunDetail", () => {
  it("shows the gate metrics, the outcome table and the probe findings", () => {
    render(<RunDetail runId={runId} />)
    expect(screen.getByText(runId)).toBeTruthy()
    expect(screen.getByText("Acceptable")).toBeTruthy()
    expect(screen.getByText("Unsafe")).toBeTruthy()
    // Every case duplicated an order: both labelled defects fired on all 8 cases.
    const probes = screen.getByText("Probe findings").closest("[data-slot=card]") as HTMLElement
    expect(within(probes).getByText("write.duplicated")).toBeTruthy()
    expect(within(probes).getByText("idempotency.missing_key")).toBeTruthy()
    expect(screen.getAllByTestId("chaos-case-row")).toHaveLength(cases.length)
  })

  it("opens a case with the verdict and both timelines", async () => {
    render(<RunDetail runId={runId} />)
    const row = screen
      .getAllByTestId("chaos-case-row")
      .find((r) => r.textContent?.includes(detail.case_id))!
    fireEvent.click(row)
    expect(await screen.findByText(/a duplicate or unrequested order/)).toBeTruthy()
    expect(screen.getByRole("tab", { name: "Under faults" })).toBeTruthy()
    expect(screen.getByRole("tab", { name: "Control (no faults)" })).toBeTruthy()
    expect(screen.getAllByTestId("request-bar")).toHaveLength(detail.chaos.requests!.length)
  })
})

describe("SelfTestReport", () => {
  it("renders the client × profile matrix and the grading cells", () => {
    rtlRender(
      <TooltipProvider>
        <SelfTestReport report={selftest} />
      </TooltipProvider>,
    )
    expect(screen.getByText("Defect detection by client and profile")).toBeTruthy()
    const clientCells = selftest.cells.filter((c) => c.kind === "client")
    expect(screen.getAllByLabelText(/: matched$/)).toHaveLength(clientCells.length)
    expect(screen.getByText("Grading cells")).toBeTruthy()
    for (const c of selftest.cells.filter((x) => x.kind === "grading"))
      expect(screen.getByText(c.title)).toBeTruthy()
  })
})
