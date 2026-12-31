import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render as rtlRender, screen, within } from "@testing-library/react"
import type { ReactElement } from "react"
import { afterEach, describe, expect, it } from "vitest"

import { TooltipProvider } from "@/components/ui/tooltip"
import type {
  DmItemDetail,
  DmLabelSetSummary,
  DmOverview,
  DmPage,
  DmRow,
  DmSelfTest,
  DmStudyOut,
} from "@/lib/api/client"
import { minerKeys } from "@/lib/api/disagreement-miner"

import { AnnotatorsTab } from "../annotators-tab"
import { DatasetsTab } from "../datasets-tab"
import { Explorer } from "../explorer"
import { KappaChart } from "../kappa-chart"
import { clauseText, conditionText } from "../primitives"
import { diffClauses, RubricTab } from "../rubric-tab"
import { SelfTestReport } from "../selftest-tab"
import { StudySummary } from "../study-summary"
import fixture from "./fixture-study.json"

// Real API responses: an offline study on 240 synthetic items (seed 7), its first
// page of disagreements, one item it fixed, the label sets and a full self-test.
const overview = fixture.overview as unknown as DmOverview
const study = fixture.study as unknown as DmStudyOut
const page = fixture.page as unknown as DmPage
const fixedRow = fixture.fixedRow as unknown as DmRow
const item = fixture.item as unknown as DmItemDetail
const datasets = fixture.datasets as unknown as DmLabelSetSummary[]
const selftest = fixture.selftest as unknown as DmSelfTest

function render(ui: ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  qc.setQueryData(minerKeys.rows(study.id, { change: "all", offset: 0, limit: 25 }), page)
  qc.setQueryData(minerKeys.item(study.id, fixedRow.item_id), item)
  qc.setQueryData(minerKeys.datasets, datasets)
  return rtlRender(
    <QueryClientProvider client={qc}>
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>,
  )
}

afterEach(cleanup)

const final = study.rubrics[study.rubrics.length - 1]!

describe("study summary", () => {
  it("reports test κ per criterion beside the experts' own agreement", () => {
    render(<StudySummary study={study} overview={overview} />)
    expect(screen.getByText("Mean κ on test, v1 → final")).toBeTruthy()
    for (const f of study.final) {
      const cells = screen.getAllByText(f.criterion)
      expect(cells.length).toBeGreaterThan(0)
    }
    // Every revised criterion is marked; correctness (contested) is not.
    const revised = study.final.filter((f) => f.changed).map((f) => f.criterion)
    expect(revised).not.toContain("correctness")
    expect(screen.getAllByText("revised")).toHaveLength(revised.length)
  })

  it("shows every round, cluster and gate decision with its reason", () => {
    render(<StudySummary study={study} overview={overview} />)
    for (const r of study.rounds) expect(screen.getByText(`Round ${r.index}`)).toBeTruthy()
    const contested = study.rounds.reduce(
      (n, r) => n + r.clusters.filter((c) => c.status === "contested").length,
      0,
    )
    expect(screen.queryAllByText("contested: route to people")).toHaveLength(contested)
    // The criterion the experts split on never gets a rubric edit.
    const proposals = study.rounds.flatMap((r) => r.proposals)
    expect(
      proposals.filter((p) => p.criterion === "correctness" && p.decision === "accepted"),
    ).toEqual([])
    const accepted = study.rounds
      .flatMap((r) => r.proposals)
      .filter((p) => p.decision === "accepted")
    expect(accepted.length).toBe(study.rounds.reduce((n, r) => n + r.adopted.length, 0))
    expect(screen.getAllByText("accepted")).toHaveLength(accepted.length)
    expect(screen.getByText(accepted[0]!.reason)).toBeTruthy()
  })
})

describe("κ chart", () => {
  it("toggles to an accessible table", () => {
    render(<KappaChart rows={study.final} />)
    const toggle = screen.getByRole("button", { name: "Show table" })
    expect(toggle.getAttribute("aria-pressed")).toBe("false")
    expect(screen.getByRole("img")).toBeTruthy()
    fireEvent.click(toggle)
    expect(screen.getByRole("button", { name: "Show chart" }).getAttribute("aria-pressed")).toBe(
      "true",
    )
    const rows = screen.getAllByRole("row")
    expect(rows).toHaveLength(study.final.length + 1)
    const g = study.final.find((f) => f.criterion === "grounding")!
    const row = screen.getByText("grounding").closest("tr")!
    expect(within(row).getByText(g.kappa_final.toFixed(3))).toBeTruthy()
  })
})

describe("rubric", () => {
  it("diffs clauses by content", () => {
    const v1 = study.rubrics[0]!
    const grounding = (r: typeof v1) =>
      r.criteria.find((c) => c.criterion === "grounding")!.clauses!
    const lines = diffClauses(grounding(v1), grounding(final))
    expect(lines.some((l) => l.kind === "added")).toBe(true)
    expect(lines.some((l) => l.kind === "removed")).toBe(true)
    expect(diffClauses(grounding(v1), grounding(v1)).every((l) => l.kind === "same")).toBe(true)
  })

  it("shows v1 → final with added and removed rules and a change log", () => {
    render(<RubricTab study={study} overview={overview} />)
    expect(screen.getAllByLabelText("added").length).toBeGreaterThan(0)
    expect(screen.getAllByLabelText("removed").length).toBeGreaterThan(0)
    expect(screen.getByText("Change log")).toBeTruthy()
    expect(screen.getByText(final.changes![0]!)).toBeTruthy()
  })

  it("words conditions with the feature vocabulary", () => {
    const features = Object.fromEntries(overview.features.map((f) => [f.id, f]))
    expect(conditionText({ feature: "hedges", op: "is", value: false }, features)).toBe(
      features.hedges!.no,
    )
    expect(conditionText({ feature: "word_count", op: "lt", value: 30 }, features)).toContain(
      "< 30",
    )
    const clause = {
      id: "x",
      effect: 0 as const,
      origin: "v1",
      when: [{ feature: "hedges", op: "is" as const, value: true }],
    }
    expect(clauseText(clause, features)).toBe(`fail (0) if ${features.hedges!.yes}`)
  })
})

describe("explorer", () => {
  it("lists disagreements and opens one side by side", async () => {
    render(<Explorer study={study} overview={overview} />)
    expect(screen.getByText(`1–25 of ${page.total}`)).toBeTruthy()
    expect(screen.getAllByRole("row")).toHaveLength(26)
    expect(screen.getByRole("link", { name: /CSV/ }).getAttribute("href")).toBe(
      `/api/v1/disagreement-miner/studies/${study.id}/export.csv`,
    )
    const first = page.rows[0]!
    fireEvent.click(screen.getAllByText(first.item_id)[0]!.closest("tr")!)
    const dialog = await screen.findByRole("dialog")
    expect(within(dialog).getByText(first.item_id)).toBeTruthy()
  })
})

describe("item sheet", () => {
  it("puts annotators, both judge rubrics and the exact prompt together", async () => {
    const { ItemSheet } = await import("../item-sheet")
    render(<ItemSheet study={study} overview={overview} row={fixedRow} onOpenChange={() => {}} />)
    expect(await screen.findByText("Experts and judge, side by side")).toBeTruthy()
    expect(screen.getByText(item.item.reply)).toBeTruthy()
    const handling = item.human.filter((h) => h.criterion === fixedRow.criterion)
    for (const h of handling)
      if (h.rationale) expect(screen.getAllByText(h.rationale).length).toBeGreaterThan(0)
    const [v1, fin] = item.judges
    expect(v1!.scores[fixedRow.criterion]).toBe(fixedRow.v1_score)
    expect(fin!.scores[fixedRow.criterion]).toBe(fixedRow.final_score)
    expect(screen.getByText(fin!.rationales[fixedRow.criterion]!)).toBeTruthy()
    expect(screen.getByText(/Exact judge prompt/)).toBeTruthy()
    expect(document.body.textContent).toContain("Rubric")
  })
})

describe("annotators", () => {
  it("flags only the careless annotator", () => {
    render(<AnnotatorsTab study={study} overview={overview} />)
    const flagged = study.annotators.filter((a) => a.flagged).map((a) => a.annotator_id)
    expect(flagged).toEqual(["ann_new"])
    const row = screen.getByText("ann_new").closest("tr")!
    expect(within(row).getByText("flagged")).toBeTruthy()
    expect(within(row).getByText("New annotator")).toBeTruthy()
    expect(screen.getAllByText("flagged")).toHaveLength(1)
  })
})

describe("label sets", () => {
  it("lists saved sets with export buttons", () => {
    render(<DatasetsTab />)
    const ds = datasets[0]!
    const row = screen.getByText(ds.id).closest("tr")!
    expect(within(row).getByText(String(ds.human_labels))).toBeTruthy()
    expect(within(row).getByRole("button", { name: /Label Studio/ })).toBeTruthy()
    expect(screen.getByRole("button", { name: /Import/ }).hasAttribute("disabled")).toBe(true)
  })
})

describe("self-test", () => {
  it("shows ten passing checks", () => {
    render(<SelfTestReport report={selftest} />)
    expect(selftest.passed).toBe(true)
    expect(screen.getByText(`10 / ${selftest.checks.length}`)).toBeTruthy()
    expect(screen.getAllByText("PASS")).toHaveLength(10)
    expect(screen.getByText("Gate rejects a harmful and a noise revision")).toBeTruthy()
  })
})
