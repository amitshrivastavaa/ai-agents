import type { ComponentType } from "react"

import { GoldenDatasetView } from "@/components/golden/golden-view"
import { TrajectoryGraderView } from "@/components/trajectory/trajectory-view"

/**
 * Project-specific dashboards, keyed by registry slug. Projects without an
 * entry fall back to the generic overview + runs layout.
 */
export const PROJECT_VIEWS: Partial<Record<string, ComponentType>> = {
  "golden-dataset": GoldenDatasetView,
  "trajectory-grader": TrajectoryGraderView,
}
