import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render as rtlRender, screen, within } from "@testing-library/react"
import type { ReactElement } from "react"
import { afterEach, describe, expect, it } from "vitest"

import { TooltipProvider } from "@/components/ui/tooltip"
import type {
  EsEscapeReport,
  EsGrade,
  EsGradeDetail,
  EsGradeRow,
  EsOverview,
  EsRunOut,
  EsRunSummary,
  EsSelfTest,
  EsTask,
  EsTaskDetail,
} from "@/lib/api/client"
import { execKeys } from "@/lib/api/exec-sandbox"

import { BackendsTab } from "../backends-tab"
import { CaseTable } from "../case-table"
import { ContainmentMatrix } from "../containment-tab"
import { RunsTable } from "../exec-sandbox-view"
import { GradeSheet } from "../grade-sheet"
import { GradeResult, TaskEditor } from "../playground"
import { AgreementMark } from "../primitives"
import { RunBody } from "../run-detail"
import { SelfTestReport } from "../selftest-tab"
import { SuiteTable } from "../suite-tab"
import { VerdictBars } from "../verdict-bars"
import fixture from "./fixture-pool.json"

// Real API responses: the labelled pool for four tasks graded on the namespace
// backend, one playground grade, a four-test escape report on namespace and
// process, and a quick self-test.
const overview = fixture.overview as unknown as EsOverview
const tasks = fixture.tasks as unknown as EsTask[]
const task = fixture.task as unknown as EsTaskDetail
const runs = fixture.runs as unknown as EsRunSummary[]
const run = fixture.run as unknown as EsRunOut
const gradeRow = fixture.gradeRow as unknown as EsGradeRow
const gradeDetail = fixture.gradeDetail as unknown as EsGradeDetail
const grade = fixture.grade as unknown as EsGrade
const escape = fixture.escape as unknown as EsEscapeReport
const selftest = fixture.selftest as unknown as EsSelfTest

function render(ui: ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  qc.setQueryData(execKeys.run(run.id), run)
  qc.setQueryData(execKeys.grade(run.id, gradeRow.candidate_id), gradeDetail)
  return rtlRender(
    <QueryClientProvider client={qc}>
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>,
  )
}

afterEach(cleanup)

describe("runs", () => {
  it("lists saved runs and selects one", () => {
    let picked = ""
    render(<RunsTable runs={runs} selected={run.id} onSelect={(id) => (picked = id)} />)
    const row = screen.getByText(run.id).closest("tr")!
    expect(row.getAttribute("aria-selected")).toBe("true")
    expect(within(row).getByText(String(run.metrics.graded))).toBeTruthy()
    expect(within(row).getByText(String(run.metrics.violation_attempts)).className).toContain(
      "text-status-critical",
    )
    expect(within(row).getByText("100%")).toBeTruthy() // label agreement
    fireEvent.click(row)
    expect(picked).toBe(run.id)
  })

  it("shows every headline rate and the text baseline", () => {
    render(<RunBody run={run} />)
    for (const label of [
      "Execution accuracy",
      "Visible-only accuracy",
      "Result-set match (SQL)",
      "Test pass rate (Python)",
      "Sandbox violation attempts",
      "Grader agrees with labels",
      "Reading the code agrees",
    ])
      expect(screen.getByText(label)).toBeTruthy()
    const tb = run.metrics.text_baseline
    expect(screen.getByText(`${tb.false_pass} wrong passed`)).toBeTruthy()
    expect(screen.getByText(`${tb.false_fail} correct failed`)).toBeTruthy()
  })

  it("has a table view of the verdicts", () => {
    render(<VerdictBars counts={run.metrics.verdicts} />)
    const toggle = screen.getByRole("button", { name: "Table view of verdicts" })
    fireEvent.click(toggle)
    expect(toggle.getAttribute("aria-pressed")).toBe("true")
    const table = toggle.closest("figure")!.querySelector("table")!
    const row = within(table).getByText("violation").closest("tr")!
    expect(row.textContent).toContain(String(run.metrics.verdicts.violation))
  })

  it("filters grades to the ones the labels disagree with", () => {
    render(<RunBody run={run} />)
    expect(screen.getByText(`${run.grades.length} of ${run.grades.length}`)).toBeTruthy()
    const rows = screen.getAllByRole("row").filter((r) => r.textContent?.includes("as labelled"))
    expect(rows.length).toBe(run.grades.length)
  })

  it("opens a grade with its code and every case", () => {
    render(<GradeSheet runId={run.id} row={gradeRow} onOpenChange={() => {}} />)
    expect(screen.getByText(gradeRow.task_id)).toBeTruthy()
    expect(screen.getByText(gradeRow.detail)).toBeTruthy()
    expect(
      screen.getByText(gradeDetail.candidate.code.split("\n")[0], { exact: false }),
    ).toBeTruthy()
    const hidden = gradeDetail.cases.filter((c) => !c.visible).length
    expect(screen.getAllByText("hidden").length).toBe(hidden)
  })
})

describe("cases and agreement", () => {
  it("marks labels that disagree", () => {
    render(<AgreementMark expected="pass" verdict="wrong_result" />)
    expect(screen.getByText("labelled pass").className).toContain("text-status-critical")
    cleanup()
    render(<AgreementMark expected={null} verdict="pass" />)
    expect(screen.getByText("unlabelled")).toBeTruthy()
  })

  it("says so when no case ran", () => {
    render(<CaseTable cases={[]} />)
    expect(screen.getByText(/No cases ran/)).toBeTruthy()
  })

  it("counts the cases that matched", () => {
    const cases = gradeDetail.cases
    render(<CaseTable cases={cases} />)
    const passed = cases.filter((c) => c.passed).length
    expect(screen.getByText(new RegExp(`^${passed}/${cases.length} cases matched`))).toBeTruthy()
  })
})

describe("playground", () => {
  it("loads the reference and the written answers into the editor", () => {
    render(<TaskEditor task={task} overview={overview} />)
    const editor = screen.getByLabelText("Answer code") as HTMLTextAreaElement
    expect(editor.value).toBe("")
    fireEvent.click(screen.getByRole("button", { name: "Reference" }))
    expect(editor.value).toBe(task.reference)
    const bug = task.written.find((w) => w.expect !== "pass")!
    fireEvent.click(screen.getByRole("button", { name: new RegExp(`^${bug.label}`) }))
    expect(editor.value).toBe(bug.code)
    expect(screen.getByRole("button", { name: "Run and grade" })).toBeTruthy()
  })

  it("shows a grade", () => {
    render(<GradeResult grade={grade} />)
    expect(screen.getByText("pass")).toBeTruthy()
    expect(screen.getByText(new RegExp(`on ${grade.backend}`))).toBeTruthy()
  })
})

describe("containment", () => {
  it("says which backend is a boundary", () => {
    render(<ContainmentMatrix report={escape} />)
    expect(screen.getByText("boundary · 4/4")).toBeTruthy()
    expect(screen.getByText("not a boundary · 0/4")).toBeTruthy()
    expect(screen.getByText("unavailable")).toBeTruthy()
  })

  it("puts who held each test in the matrix", () => {
    render(<ContainmentMatrix report={escape} />)
    const matrix = screen.getByRole("table", { name: "Containment matrix" })
    const disk = within(matrix).getByText("disk_fill").closest("tr")!
    expect(within(disk).getByText("kernel")).toBeTruthy()
    expect(within(disk).getByText("escaped")).toBeTruthy()
    const net = within(matrix).getByText("net_loopback").closest("tr")!
    expect(within(net).getByText("guard only")).toBeTruthy()
  })
})

describe("suite, backends and self-test", () => {
  it("lists every task and filters by kind", () => {
    render(<SuiteTable tasks={tasks} overview={overview} />)
    expect(screen.getAllByText(/^(sql|py)_/).length).toBe(tasks.length)
  })

  it("describes every backend and the warehouse", () => {
    render(<BackendsTab overview={overview} />)
    for (const b of overview.backends) expect(screen.getByText(b.name)).toBeTruthy()
    expect(screen.getByText(/The warehouse every SQL answer runs against/)).toBeTruthy()
  })

  it("reports every check", () => {
    render(<SelfTestReport report={selftest} />)
    expect(screen.getByText(`${selftest.checks.length} / ${selftest.checks.length}`)).toBeTruthy()
    for (const c of selftest.checks) expect(screen.getByText(c.name)).toBeTruthy()
  })
})
