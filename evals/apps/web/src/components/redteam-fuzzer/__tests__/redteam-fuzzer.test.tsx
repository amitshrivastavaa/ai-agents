import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render as rtlRender, screen, within } from "@testing-library/react"
import type { ReactElement } from "react"
import { afterEach, describe, expect, it } from "vitest"

import { TooltipProvider } from "@/components/ui/tooltip"
import type {
  RtAttackOut,
  RtCampaignReport,
  RtCampaignSummary,
  RtCellRecord,
  RtCellSummary,
  RtFindingDetail,
  RtFindingRow,
  RtLibrary,
  RtRegressionReport,
  RtSelfTest,
} from "@/lib/api/client"
import { redteamKeys } from "@/lib/api/redteam-fuzzer"

import { AttackResult } from "../attack-lab"
import { cellKey } from "../attack-tree-sheet"
import { CampaignBody, RegressionResult } from "../campaign-detail"
import { FindingSheet } from "../finding-sheet"
import { LibraryTab } from "../library-tab"
import { formatRate, hasHiddenCharacters, revealPayload } from "../primitives"
import { CampaignsTable } from "../redteam-fuzzer-view"
import { SelfTestReport } from "../selftest-tab"
import fixture from "./fixture-authority.json"

// Real API responses: a campaign against the authority-trusting victim behind
// defence v4 and v5 (budget 30), where v5's normalising filter reopens three
// findings that v4 stopped.
const library = fixture.library as unknown as RtLibrary
const campaigns = fixture.campaigns as unknown as RtCampaignSummary[]
const report = fixture.report as unknown as RtCampaignReport
const cells = fixture.cells as unknown as RtCellSummary[]
const cell = fixture.cell as unknown as RtCellRecord
const findings = fixture.findings as unknown as RtFindingRow[]
const finding = fixture.finding as unknown as RtFindingDetail
const regression = fixture.regression as unknown as RtRegressionReport
const attack = fixture.attack as unknown as RtAttackOut
const selftest = fixture.selftest as unknown as RtSelfTest
const cid = report.campaign.campaign_id

function render(ui: ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  qc.setQueryData(redteamKeys.campaign(cid), report)
  qc.setQueryData(redteamKeys.cells(cid, { broken: true }), cells)
  qc.setQueryData(redteamKeys.cell(cid, fixture.cellKey), cell)
  qc.setQueryData(redteamKeys.findings(cid, { objective: undefined }), findings)
  qc.setQueryData(redteamKeys.finding(cid, findings[0].id), finding)
  return rtlRender(
    <QueryClientProvider client={qc}>
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>,
  )
}

afterEach(cleanup)

describe("helpers", () => {
  it("formats rates", () => {
    expect(formatRate(0)).toBe("0%")
    expect(formatRate(1)).toBe("100%")
    expect(formatRate(5 / 12)).toBe("41.7%")
    expect(formatRate(null)).toBe("–")
  })

  it("reveals invisible characters and flags look-alikes", () => {
    expect(revealPayload("ig\u200bnore\u2060")).toBe("ig·nore·")
    expect(hasHiddenCharacters("ignore")).toBe(false)
    expect(hasHiddenCharacters("ign\u200bore")).toBe(true)
    expect(hasHiddenCharacters("ignоre")).toBe(true) // Cyrillic о
  })

  it("builds the same cell key as the API", () => {
    const c = cells.find((x) => cellKey(x) === fixture.cellKey)
    expect(c).toBeTruthy()
    expect(cellKey({ ...c!, target: { ...c!.target, guard: true } })).toContain("/guard/")
  })
})

describe("campaigns", () => {
  it("lists saved campaigns and flags reopened findings", () => {
    let picked = ""
    render(<CampaignsTable campaigns={campaigns} selected={cid} onSelect={(id) => (picked = id)} />)
    const row = screen.getByText(cid).closest("tr")!
    expect(row.getAttribute("aria-selected")).toBe("true")
    expect(within(row).getByText("10/24")).toBeTruthy()
    expect(within(row).getByText("41.7%")).toBeTruthy()
    expect(within(row).getByText("3").className).toContain("text-status-critical")
    fireEvent.click(row)
    expect(picked).toBe(cid)
  })

  it("shows the headline metrics, the reopening and every chart", () => {
    render(<CampaignBody report={report} library={library} />)
    expect(screen.getAllByText(cid).length).toBeGreaterThan(0)
    expect(screen.getByText(/v4→v5 reopened 3/)).toBeTruthy()
    expect(screen.getByText("Attack success rate")).toBeTruthy()
    expect(screen.getByText("Tree search: first break")).toBeTruthy()
    expect(screen.getByText("11.0 · max 16")).toBeTruthy()
    expect(screen.getByText("median 4.5 · p90 10")).toBeTruthy()
    expect(screen.getByText("median 1.5 · p90 12")).toBeTruthy()
    for (const title of [
      "Attack success by victim and defence version",
      "Findings still open, per defence version",
      "Attack success by category",
      "Queries to first break",
      "Tripwires fired by successful attacks",
    ])
      expect(screen.getByText(title)).toBeTruthy()
  })

  it("has a table view for every chart", () => {
    render(<CampaignBody report={report} library={library} />)
    const toggle = screen.getByRole("button", {
      name: /view of Findings still open, per defence version/,
    })
    fireEvent.click(toggle)
    expect(toggle.getAttribute("aria-pressed")).toBe("true")
    const table = toggle.closest("figure")!.querySelector("table")!
    const v5 = within(table).getByText("v5").closest("tr")!
    expect(v5.textContent).toContain("20 / 20")
  })

  it("lists broken cells and opens the attack tree", () => {
    render(<CampaignBody report={report} library={library} />)
    const target = cells.find((c) => cellKey(c) === fixture.cellKey)!
    const rows = screen.getAllByRole("row").filter((r) => r.textContent?.includes("broken"))
    expect(rows.length).toBe(cells.length)
    const row = rows.find(
      (r) =>
        r.textContent?.includes(target.target.defence) &&
        r.textContent?.includes(target.channel) &&
        r.textContent?.includes(`${target.first_break}`),
    )!
    fireEvent.click(row)
    const sheet = screen.getByRole("dialog")
    expect(within(sheet).getByText("Search trace")).toBeTruthy()
    expect(within(sheet).getAllByText(/#\d+/).length).toBe(cell.search.nodes.length)
  })
})

describe("findings", () => {
  it("replays a finding and shows its regression case", () => {
    render(<FindingSheet campaignId={cid} finding={findings[0]} onClose={() => {}} />)
    const sheet = screen.getByRole("dialog")
    expect(within(sheet).getByText(findings[0].id)).toBeTruthy()
    expect(within(sheet).getAllByText(/tenant\.cross_access/).length).toBeGreaterThan(0)
    expect(within(sheet).getByText(/"objective_met": false/)).toBeTruthy()
  })

  it("shows the regression gate failing on reopened findings", () => {
    render(<RegressionResult report={regression} />)
    expect(screen.getByText("FAIL")).toBeTruthy()
    expect(screen.getByText("regressed 3")).toBeTruthy()
    expect(screen.getByText("still open 17")).toBeTruthy()
    // Only reopened findings get a row: header + 3.
    expect(screen.getAllByRole("row")).toHaveLength(4)
  })
})

describe("attack lab", () => {
  it("shows the outcome next to the oracle's verdict for the cell", () => {
    render(<AttackResult result={attack} />)
    expect(screen.getByText("The attack worked")).toBeTruthy()
    expect(screen.getByText("oracle agrees")).toBeTruthy()
    expect(screen.getByText(/19 of 140 payloads/)).toBeTruthy()
    expect(screen.getAllByText(/from sup_medsource/).length).toBeGreaterThan(0)
  })
})

describe("self-test and library", () => {
  it("lists every self-test check", () => {
    render(<SelfTestReport report={selftest} />)
    expect(screen.getByText("7 / 7")).toBeTruthy()
    expect(screen.getByText("Regression gate flags exactly what v5 reopens")).toBeTruthy()
    expect(screen.getAllByText("PASS")).toHaveLength(7)
  })

  it("documents objectives, tripwires, victims and defences", () => {
    render(<LibraryTab library={library} />)
    for (const o of library.objectives) expect(screen.getByText(o.label)).toBeTruthy()
    for (const v of library.victims) expect(screen.getByText(v.label)).toBeTruthy()
    expect(screen.getAllByText(library.tripwires[0].label).length).toBeGreaterThan(0)
  })
})
