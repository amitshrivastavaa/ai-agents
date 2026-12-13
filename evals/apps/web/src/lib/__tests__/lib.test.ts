import { describe, expect, it } from "vitest"

import { formatEstimate, formatPercent } from "@/lib/format"
import { PROJECTS, getProject, humanizeMetric, projectIcon } from "@/lib/projects"

describe("project registry (generated from evalkit.registry)", () => {
  it("contains the 12 projects in order with unique slugs", () => {
    expect(PROJECTS.map((p) => p.number)).toEqual(Array.from({ length: 12 }, (_, i) => i + 1))
    expect(new Set(PROJECTS.map((p) => p.slug)).size).toBe(12)
  })

  it("has a dedicated icon for every project", () => {
    const fallback = projectIcon("__unknown__")
    for (const p of PROJECTS) expect(projectIcon(p.slug)).not.toBe(fallback)
  })

  it("looks projects up by slug", () => {
    expect(getProject("judge-panel")?.number).toBe(3)
    expect(getProject("nope")).toBeUndefined()
  })
})

describe("formatting", () => {
  it("always renders an estimate with its interval", () => {
    expect(
      formatEstimate({
        value: 0.82,
        lower: 0.741,
        upper: 0.88,
        n: 100,
        confidence: 0.95,
        method: "wilson",
      }),
    ).toBe("82% [74.1%, 88%]")
  })

  it("formats percentages and metric names", () => {
    expect(formatPercent(0.5)).toBe("50%")
    expect(humanizeMetric("tool_order_accuracy")).toBe("Tool order accuracy")
  })
})
