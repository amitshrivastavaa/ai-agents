import { HealthCards } from "@/components/app/health-cards"
import { PageHeader } from "@/components/app/page-header"
import { ProjectCard } from "@/components/app/project-card"
import { RunsTable } from "@/components/app/runs-table"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { PROJECTS } from "@/lib/projects"

export default function OverviewPage() {
  return (
    <div className="space-y-8">
      <PageHeader
        title="Agent Eval Platform"
        description="Measure agent quality with rigorous data, step-level grading, calibrated judges, adversarial and chaos testing, deployment gates and online telemetry."
      />
      <HealthCards />
      <section aria-labelledby="projects-heading" className="space-y-4">
        <h2 id="projects-heading" className="text-lg font-semibold">
          Eval projects
        </h2>
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {PROJECTS.map((p) => (
            <ProjectCard key={p.slug} project={p} />
          ))}
        </div>
      </section>
      <Card>
        <CardHeader>
          <CardTitle>Recent runs</CardTitle>
        </CardHeader>
        <CardContent>
          <RunsTable />
        </CardContent>
      </Card>
    </div>
  )
}
