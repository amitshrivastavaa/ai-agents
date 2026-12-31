import type { Metadata } from "next"

import { PageHeader } from "@/components/app/page-header"
import { RunsTable } from "@/components/app/runs-table"
import { Card, CardContent } from "@/components/ui/card"

export const metadata: Metadata = { title: "Runs" }

export default function RunsPage() {
  return (
    <div className="space-y-6">
      <PageHeader title="Runs" description="Every recorded eval run across all projects." />
      <Card>
        <CardContent className="pt-6">
          <RunsTable />
        </CardContent>
      </Card>
    </div>
  )
}
