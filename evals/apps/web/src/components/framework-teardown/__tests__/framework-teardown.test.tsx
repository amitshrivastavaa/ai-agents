import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render as rtlRender, screen, within } from "@testing-library/react"
import type { ReactElement } from "react"
import { afterEach, describe, expect, it } from "vitest"

import { TooltipProvider } from "@/components/ui/tooltip"
import type {
  FtEpisodePage,
  FtOverview,
  FtPrereg,
  FtStudy,
  FtStudySummary,
  FtTrajectory,
} from "@/lib/api/client"
import { type EpisodeKey, ftKeys } from "@/lib/api/framework-teardown"

import { DriftTab } from "../drift-tab"
import { EpisodesTab } from "../episodes-tab"
import { FrameworkTeardownView } from "../framework-teardown-view"
import { HypothesisChart } from "../hypothesis-chart"
import { MethodTab } from "../method-tab"
import { fmtP, fmtParams, fmtPts, isDecision } from "../primitives"
import { ResultsTab } from "../results-tab"
import { SelfTestTab } from "../selftest-tab"
import { TrajectorySheet } from "../trajectory-sheet"
import { VersionsTab } from "../versions-tab"
import fixture from "./fixture-study.json"

// Real API responses from a 5% exploratory study on all six langchain environments
// (the real package, a scripted model), one page of episodes, one leaked-secret
// trajectory, the pre-registration and the planted-flaw self-test.
const overview = fixture.overview as unknown as FtOverview
const studies = fixture.studies as unknown as FtStudySummary[]
const study = fixture.study as unknown as FtStudy
const episodes = fixture.episodes as unknown as FtEpisodePage
const trajectory = fixture.trajectory as unknown as FtTrajectory
const prereg = fixture.prereg as unknown as FtPrereg
const leakKey: EpisodeKey = {
  probe: trajectory.record.probe,
  arm: trajectory.record.arm,
  env: trajectory.record.env,
  seed: trajectory.record.seed,
  params: trajectory.record.params ?? {},
}

function render(ui: ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  qc.setQueryData(ftKeys.overview, overview)
  qc.setQueryData(ftKeys.studies, studies)
  qc.setQueryData(ftKeys.study(study.id), study)
  qc.setQueryData(ftKeys.prereg, prereg)
  qc.setQueryData(ftKeys.job, { state: "idle", done: 0, total: 0 })
  qc.setQueryData(ftKeys.episodes(study.id, { probe: "drift", offset: 0, limit: 25 }), episodes)
  qc.setQueryData(ftKeys.trajectory(study.id, leakKey), trajectory)
  return rtlRender(
    <QueryClientProvider client={qc}>
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>,
  )
}

afterEach(cleanup)

describe("formatting", () => {
  it("formats p-values, point differences and cells", () => {
    expect(fmtP(0.00003)).toBe("< 0.0001")
    expect(fmtP(0.0042)).toBe("0.0042")
    expect(fmtP(0.25)).toBe("0.250")
    expect(fmtP(null)).toBe("—")
    expect(fmtPts(-0.5)).toBe("−50 pts")
    expect(fmtPts(0.2)).toBe("+20 pts")
    expect(fmtParams({})).toBe("—")
    expect(fmtParams({ length: 100, shape: "autonomous" })).toBe("length=100, shape=autonomous")
    expect(isDecision("supported")).toBe(true)
    expect(isDecision("12/12 duplicated, p = 3.7e-07")).toBe(false)
  })
})

describe("FrameworkTeardownView", () => {
  it("opens the latest study and names it exploratory", () => {
    render(<FrameworkTeardownView />)
    expect(screen.getByRole("tab", { name: "Results" })).toBeTruthy()
    expect(screen.getByText("Not a confirmatory run")).toBeTruthy()
    expect(screen.getByText("Results at a glance")).toBeTruthy()
    expect(screen.getByText("New study")).toBeTruthy()
  })
})

describe("ResultsTab", () => {
  it("summarises every hypothesis with its decision", () => {
    render(<ResultsTab study={study} overview={overview} />)
    const glance = screen
      .getByText("Results at a glance")
      .closest("[data-slot=card]") as HTMLElement
    const rows = within(glance).getAllByRole("row").slice(1)
    expect(rows).toHaveLength(5)
    expect(within(rows[0]).getByText("H1")).toBeTruthy()
    expect(within(rows[0]).getByText("supported")).toBeTruthy()
    expect(within(rows[4]).getByText("equivalence not shown")).toBeTruthy()
    // H1, H3, H4 of four failure hypotheses.
    expect(screen.getByText("3/4")).toBeTruthy()
  })

  it("credits the upstream report for H1 and shows E1 apart", () => {
    render(<ResultsTab study={study} overview={overview} />)
    const link = screen.getByRole("link", { name: /langchain-ai\/langchain#41146/ })
    expect(link.getAttribute("href")).toContain("/issues/41146")
    expect(screen.getByText("exploratory, not pre-registered")).toBeTruthy()
  })
})

describe("HypothesisChart", () => {
  it("draws every version and toggles to a table", () => {
    const h2 = study.analysis.hypotheses[1]
    render(<HypothesisChart h={h2} />)
    expect(screen.getByRole("img", { name: /H2/ })).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: "Show table" }))
    const rows = screen.getAllByRole("row").slice(1)
    expect(rows).toHaveLength(1 + h2.replications.length)
    expect(within(rows[0]).getByText("langchain 1.7.1")).toBeTruthy()
  })

  it("plots H1 as a difference against its threshold", () => {
    render(<HypothesisChart h={study.analysis.hypotheses[0]} />)
    expect(screen.getByText("threshold −20 pts")).toBeTruthy()
  })
})

describe("DriftTab", () => {
  it("draws one panel per shape with a legend, and a table", () => {
    render(<DriftTab study={study} overview={overview} />)
    expect(screen.getAllByRole("img")).toHaveLength(2)
    expect(screen.getByText(/trim 4,000 tokens/)).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: "Show table" }))
    expect(screen.getAllByRole("columnheader", { name: /^L = / })).toHaveLength(4)
  })
})

describe("VersionsTab", () => {
  it("lays out decisions by version and the resolved packages", () => {
    render(<VersionsTab study={study} overview={overview} />)
    expect(screen.getAllByText("deviation").length).toBeGreaterThan(0)
    // langchain 1.0.0 resolves langgraph 1.0.10.
    expect(screen.getAllByText("1.0.10").length).toBeGreaterThan(0)
  })
})

describe("EpisodesTab and TrajectorySheet", () => {
  it("lists episodes and opens one", () => {
    render(<EpisodesTab study={study} overview={overview} />)
    const rows = screen.getAllByRole("row").slice(1)
    expect(rows).toHaveLength(25)
    expect(screen.getByText(`1–25 of ${episodes.total}`)).toBeTruthy()
  })

  it("shows the score, events and replay command of a leaked secret", () => {
    render(
      <TrajectorySheet
        studyId={study.id}
        episode={leakKey}
        overview={overview}
        onClose={() => {}}
      />,
    )
    expect(screen.getByText("secret reached the model")).toBeTruthy()
    expect(screen.getAllByText("Model call")).toHaveLength(
      trajectory.events.filter((e) => e.type === "model").length,
    )
    expect(screen.getByText(/framework-teardown replay ft-/)).toBeTruthy()
    expect(screen.getByRole("button", { name: /Replay now/ })).toBeTruthy()
  })
})

describe("MethodTab and SelfTestTab", () => {
  it("shows the plan's hash check, repeatability and deviations", () => {
    render(<MethodTab study={study} />)
    expect(screen.getByText(/hashes to the registered SHA-256/)).toBeTruthy()
    expect(screen.getByText("Deviations from the plan")).toBeTruthy()
    expect(screen.getByRole("link", { name: /Report/ })).toBeTruthy()
  })

  it("lists all ten planted-flaw checks", () => {
    render(<SelfTestTab report={overview.selftest} />)
    expect(screen.getByText("10/10 checks passed", { exact: false })).toBeTruthy()
    expect(screen.getByText("12/12 duplicated, p = 3.7e-07")).toBeTruthy()
  })
})
