import { createElement } from "react"
import type { LucideProps } from "lucide-react"

import { projectIcon } from "@/lib/projects"

/** Renders the registry icon for a project (icons are a UI-only concern). */
export function ProjectIcon({ slug, ...props }: { slug: string } & LucideProps) {
  return createElement(projectIcon(slug), { "aria-hidden": true, ...props })
}
