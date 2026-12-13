import { Badge } from "@/components/ui/badge"
import type { EvalRun, ProjectInfo } from "@/lib/api/client"
import { STATUS_LABEL } from "@/lib/projects"

export function ProjectStatusBadge({ status }: { status: ProjectInfo["status"] }) {
  const s = status ?? "planned"
  return (
    <Badge variant={s === "ready" ? "default" : s === "in_progress" ? "secondary" : "outline"}>
      {STATUS_LABEL[s]}
    </Badge>
  )
}

export function RunStatusBadge({ status }: { status: EvalRun["status"] }) {
  const s = status ?? "pending"
  const variant =
    s === "succeeded"
      ? "default"
      : s === "failed"
        ? "destructive"
        : s === "running"
          ? "secondary"
          : "outline"
  return <Badge variant={variant}>{s}</Badge>
}
