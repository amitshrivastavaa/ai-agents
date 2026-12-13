import type { Metadata } from "next"
import { notFound } from "next/navigation"

import { PageHeader } from "@/components/app/page-header"
import { RunsTable } from "@/components/app/runs-table"
import { ProjectStatusBadge } from "@/components/app/status-badge"
import { PROJECT_VIEWS } from "@/components/project-views"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { PROJECTS, getProject, humanizeMetric } from "@/lib/projects"

export function generateStaticParams() {
  return PROJECTS.map((p) => ({ slug: p.slug }))
}

export async function generateMetadata({
  params,
}: PageProps<"/projects/[slug]">): Promise<Metadata> {
  const { slug } = await params
  return { title: getProject(slug)?.title ?? "Project" }
}

export default async function ProjectPage({ params }: PageProps<"/projects/[slug]">) {
  const { slug } = await params
  const project = getProject(slug)
  if (!project) notFound()
  const View = PROJECT_VIEWS[project.slug]

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={`Project ${String(project.number).padStart(2, "0")}`}
        title={project.title}
        description={project.build}
        actions={<ProjectStatusBadge status={project.status} />}
      />
      {View ? (
        <View />
      ) : (
        <Tabs defaultValue="overview">
          <TabsList>
            <TabsTrigger value="overview">Overview</TabsTrigger>
            <TabsTrigger value="runs">Runs</TabsTrigger>
          </TabsList>
          <TabsContent value="overview" className="space-y-4 pt-2">
            <Card>
              <CardHeader>
                <CardTitle>Why it matters</CardTitle>
                <CardDescription>{project.shows}</CardDescription>
              </CardHeader>
            </Card>
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
              {(project.key_metrics ?? []).map((m) => (
                <Card key={m}>
                  <CardHeader className="pb-2">
                    <CardDescription>{humanizeMetric(m)}</CardDescription>
                    <CardTitle className="text-2xl text-muted-foreground tabular-nums">—</CardTitle>
                  </CardHeader>
                  <CardContent className="text-xs text-muted-foreground">
                    Populated by the latest run
                  </CardContent>
                </Card>
              ))}
            </div>
          </TabsContent>
          <TabsContent value="runs" className="pt-2">
            <Card>
              <CardContent className="pt-6">
                <RunsTable project={project.slug} />
              </CardContent>
            </Card>
          </TabsContent>
        </Tabs>
      )}
    </div>
  )
}
