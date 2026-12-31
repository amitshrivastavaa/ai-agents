"use client"

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import type { JpRubric } from "@/lib/api/client"

export function RubricTab({ rubric }: { rubric: JpRubric }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          Rubric <span className="font-mono text-sm text-muted-foreground">{rubric.version}</span>
        </CardTitle>
        <CardDescription className="max-w-3xl">
          Every judge sees this text, with anchored descriptions for each score. The version is a
          hash of the text, so a run&apos;s labels always name the exact rubric they were given.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {rubric.criteria.map((c) => (
          <section key={c.id} className="space-y-2">
            <h3 className="text-sm font-medium">
              {c.title} <span className="font-mono text-xs text-muted-foreground">{c.id}</span>
            </h3>
            <p className="text-sm text-muted-foreground">{c.question}</p>
            <dl className="grid gap-1.5 text-sm sm:grid-cols-[6rem_1fr]">
              {c.anchors.map((a) => (
                <div key={a.score} className="contents">
                  <dt className="font-mono text-xs">
                    {a.score} · {a.label}
                  </dt>
                  <dd>{a.text}</dd>
                </div>
              ))}
            </dl>
          </section>
        ))}
        <section className="space-y-1">
          <h3 className="text-sm font-medium">Pairwise instruction</h3>
          <p className="text-sm text-muted-foreground">{rubric.pairwise_instruction}</p>
        </section>
      </CardContent>
    </Card>
  )
}
