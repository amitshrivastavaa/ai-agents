import Link from "next/link"

import { Card, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card"
import type { ProjectInfo } from "@/lib/api/client"

import { ProjectIcon } from "./project-icon"
import { ProjectStatusBadge } from "./status-badge"

export function ProjectCard({ project }: { project: ProjectInfo }) {
  return (
    <Link
      href={`/projects/${project.slug}`}
      className="group rounded-xl focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
    >
      <Card className="h-full transition-colors group-hover:border-foreground/20 group-hover:bg-muted/40">
        <CardHeader>
          <div className="mb-2 flex items-center justify-between">
            <div className="flex size-9 items-center justify-center rounded-lg border bg-background">
              <ProjectIcon slug={project.slug} className="size-4" />
            </div>
            <ProjectStatusBadge status={project.status} />
          </div>
          <CardTitle className="leading-snug">
            <span className="mr-1.5 text-muted-foreground tabular-nums">
              {String(project.number).padStart(2, "0")}
            </span>
            {project.title}
          </CardTitle>
          <CardDescription className="line-clamp-3">{project.build}</CardDescription>
        </CardHeader>
        <CardFooter className="mt-auto text-xs text-muted-foreground">{project.shows}</CardFooter>
      </Card>
    </Link>
  )
}
