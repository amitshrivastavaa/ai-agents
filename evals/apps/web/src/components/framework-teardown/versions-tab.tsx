"use client"

import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { FtOverview, FtStudy } from "@/lib/api/client"

import { testsOf } from "./hypothesis-chart"
import { DecisionBadge, decisionHelp, envLabel, fmtP, fmtRate } from "./primitives"

/** The packages that decide runtime behaviour, in the order they matter. */
const KEY_PACKAGES = [
  "langchain",
  "langgraph",
  "langgraph-prebuilt",
  "langchain-core",
  "langgraph-checkpoint",
]

export function VersionsTab({ study, overview }: { study: FtStudy; overview: FtOverview }) {
  const envs = study.spec.envs ?? []
  const built = new Map(study.environments.map((e) => [e.key, e]))
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Across versions</CardTitle>
          <CardDescription className="max-w-4xl">
            The same pre-registered test on every langchain version in the study. Only{" "}
            {envLabel(study.analysis.primary_env)} counts towards the confirmatory decision; the
            others show whether a behaviour is new, old, or fixed. Hover a cell for its rates.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="w-0 min-w-full overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Hypothesis</TableHead>
                  {envs.map((e) => (
                    <TableHead key={e} className="whitespace-nowrap">
                      {e}
                      {e === study.analysis.primary_env && (
                        <span className="ml-1 text-xs text-muted-foreground">(primary)</span>
                      )}
                    </TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {study.analysis.hypotheses.map((h) => {
                  const byEnv = new Map(testsOf(h).map((t) => [t.env, t]))
                  return (
                    <TableRow key={h.id}>
                      <TableCell className="min-w-64 whitespace-normal">
                        <span className="font-medium">{h.id}</span> {h.title}
                      </TableCell>
                      {envs.map((e) => {
                        const t = byEnv.get(e)
                        return (
                          <TableCell key={e}>
                            {t ? (
                              <Tooltip>
                                <TooltipTrigger asChild>
                                  <span tabIndex={0} className="inline-block">
                                    <DecisionBadge decision={t.decision} />
                                  </span>
                                </TooltipTrigger>
                                <TooltipContent className="max-w-xs text-xs">
                                  <div>
                                    framework {fmtRate(t.treatment)} · reference{" "}
                                    {fmtRate(t.control)}
                                  </div>
                                  <div>p {fmtP(t.p_holm ?? t.p_value)}</div>
                                  <div className="text-muted-foreground">
                                    {t.note || decisionHelp(t.decision)}
                                  </div>
                                </TooltipContent>
                              </Tooltip>
                            ) : (
                              <span className="text-muted-foreground">—</span>
                            )}
                          </TableCell>
                        )
                      })}
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Environments</CardTitle>
          <CardDescription className="max-w-4xl">
            Each version is installed into its own Python 3.12 environment, resolved as of a fixed
            date so the dependency set cannot drift. The versions below are what was installed for
            this study.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="w-0 min-w-full overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Environment</TableHead>
                  <TableHead>Resolved as of</TableHead>
                  {KEY_PACKAGES.slice(1).map((p) => (
                    <TableHead key={p}>{p}</TableHead>
                  ))}
                  <TableHead>Note</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {overview.environments.map((e) => {
                  const info = built.get(e.spec.key) ?? e.built
                  const inStudy = envs.includes(e.spec.key)
                  return (
                    <TableRow key={e.spec.key} className={inStudy ? undefined : "opacity-60"}>
                      <TableCell className="whitespace-nowrap">
                        langchain {e.spec.key}
                        {!e.spec.preregistered && (
                          <Badge variant="outline" className="ml-2">
                            deviation
                          </Badge>
                        )}
                        {!inStudy && (
                          <span className="ml-2 text-xs text-muted-foreground">not in study</span>
                        )}
                      </TableCell>
                      <TableCell className="text-xs whitespace-nowrap tabular-nums">
                        {e.spec.snapshot.slice(0, 10)}
                      </TableCell>
                      {KEY_PACKAGES.slice(1).map((p) => (
                        <TableCell key={p} className="font-mono text-xs">
                          {info?.packages?.[p] ?? "—"}
                        </TableCell>
                      ))}
                      <TableCell className="max-w-sm text-xs whitespace-normal text-muted-foreground">
                        {study.env_notes[e.spec.key] ?? e.spec.note}
                      </TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
