import {
  Bomb,
  Brain,
  CircleHelp,
  Coins,
  Database,
  FlaskConical,
  GitPullRequestArrow,
  Microscope,
  Radar,
  Route,
  Scale,
  ShieldAlert,
  Users,
  type LucideIcon,
} from "lucide-react"

import type { ProjectInfo } from "./api/client"
import registry from "./api/generated/projects.json"

/**
 * The project catalogue, exported from `evalkit.registry` (the single
 * source of truth) by `pnpm gen:contract`. Bundled so navigation renders
 * even when the API is unreachable.
 */
export const PROJECTS = registry as ProjectInfo[]

const ICONS: Record<string, LucideIcon> = {
  "golden-dataset": Database,
  "trajectory-grader": Route,
  "judge-panel": Scale,
  "chaos-harness": Bomb,
  "memory-eval": Brain,
  "regression-gate": GitPullRequestArrow,
  "redteam-fuzzer": ShieldAlert,
  "disagreement-miner": Users,
  "finops-pareto": Coins,
  "shadow-eval": Radar,
  "exec-sandbox": FlaskConical,
  "framework-teardown": Microscope,
}

export function projectIcon(slug: string): LucideIcon {
  return ICONS[slug] ?? CircleHelp
}

export function getProject(slug: string): ProjectInfo | undefined {
  return PROJECTS.find((p) => p.slug === slug)
}

export const STATUS_LABEL: Record<ProjectInfo["status"] & string, string> = {
  planned: "Planned",
  in_progress: "In progress",
  ready: "Ready",
}

export function humanizeMetric(name: string): string {
  return name.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase())
}
