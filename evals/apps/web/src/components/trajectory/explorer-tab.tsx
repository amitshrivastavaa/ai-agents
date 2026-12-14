"use client"

import { Loader2 } from "lucide-react"
import { useDeferredValue, useState } from "react"

import { FilterSelect } from "@/components/app/filter-select"
import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { ScrollArea } from "@/components/ui/scroll-area"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import type { PolicyOut, TrajectoryCaseDetail } from "@/lib/api/client"
import {
  type Pack,
  type SuiteSplit,
  type TrajectoryCaseFilters,
  usePolicies,
  useSimulation,
  useTrajectoryCase,
  useTrajectoryCases,
} from "@/lib/api/trajectory"
import { cn } from "@/lib/utils"

import { TrajectoryInspector } from "./inspector"
import { Json, VerdictBadge } from "./primitives"

const PAGE = 20
const REFERENCE = "reference"

export function ExplorerTab() {
  const [pack, setPack] = useState<Pack>()
  const [split, setSplit] = useState<SuiteSplit>()
  const [difficulty, setDifficulty] = useState<TrajectoryCaseFilters["difficulty"]>()
  const [query, setQuery] = useState("")
  const [offset, setOffset] = useState(0)
  const [selected, setSelected] = useState<string>()
  const [policy, setPolicy] = useState(REFERENCE)
  const [strict, setStrict] = useState(false)
  const q = useDeferredValue(query.trim())

  const cases = useTrajectoryCases({ pack, split, difficulty, q, offset, limit: PAGE })
  const caseId = selected ?? cases.data?.items[0]?.id
  const detail = useTrajectoryCase(caseId)
  const policies = usePolicies()
  // A fault that cannot apply to the chosen case falls back to the reference.
  const applicable = detail.data?.policies ?? [REFERENCE]
  const activePolicy = applicable.includes(policy) ? policy : REFERENCE
  const simulation = useSimulation(detail.data ? caseId : undefined, activePolicy, strict)

  const reset =
    <T,>(set: (v: T) => void) =>
    (v: T) => {
      set(v)
      setOffset(0)
      setSelected(undefined)
    }

  return (
    <div className="grid gap-4 lg:grid-cols-[20rem_minmax(0,1fr)]">
      <Card className="self-start">
        <CardHeader>
          <CardTitle>Cases</CardTitle>
          <CardDescription>
            {cases.data ? `${cases.data.total} matching` : "Loading…"} · pick one to replay
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <Input
            placeholder="Search id or request…"
            value={query}
            onChange={(e) => reset(setQuery)(e.target.value)}
            aria-label="Search cases"
          />
          <div className="grid grid-cols-3 gap-2">
            <FilterSelect
              label="Packs"
              value={pack}
              options={["compliance", "procurement"]}
              onChange={(v) => reset(setPack)(v as Pack | undefined)}
              className="w-full"
            />
            <FilterSelect
              label="Splits"
              value={split}
              options={["dev", "test"]}
              onChange={(v) => reset(setSplit)(v as SuiteSplit | undefined)}
              className="w-full"
            />
            <FilterSelect
              label="Levels"
              value={difficulty}
              options={["easy", "medium", "hard"]}
              onChange={(v) =>
                reset(setDifficulty)(v as TrajectoryCaseFilters["difficulty"] | undefined)
              }
              className="w-full"
            />
          </div>
          {cases.isPending ? (
            <TableSkeleton rows={8} />
          ) : cases.error ? (
            <QueryError error={cases.error} title="Could not load cases" />
          ) : cases.data.total === 0 ? (
            <EmptyState title="No cases match" />
          ) : (
            <>
              <ScrollArea className="h-[28rem] pr-2">
                <ul className="space-y-1" aria-label="Cases">
                  {cases.data.items.map((c) => (
                    <li key={c.id}>
                      <button
                        type="button"
                        onClick={() => setSelected(c.id)}
                        aria-current={c.id === caseId}
                        className={cn(
                          "w-full rounded-md border px-2 py-1.5 text-left hover:bg-muted/60",
                          c.id === caseId && "border-ring bg-muted",
                        )}
                      >
                        <div className="truncate font-mono text-[11px]">{c.id}</div>
                        <div className="line-clamp-2 text-xs text-muted-foreground">{c.input}</div>
                      </button>
                    </li>
                  ))}
                </ul>
              </ScrollArea>
              <div className="flex items-center justify-between text-xs text-muted-foreground">
                <span className="tabular-nums">
                  {offset + 1}–{Math.min(offset + PAGE, cases.data.total)} of {cases.data.total}
                </span>
                <div className="flex gap-1">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={offset === 0}
                    onClick={() => {
                      setOffset(Math.max(0, offset - PAGE))
                      setSelected(undefined)
                    }}
                  >
                    Previous
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={offset + PAGE >= cases.data.total}
                    onClick={() => {
                      setOffset(offset + PAGE)
                      setSelected(undefined)
                    }}
                  >
                    Next
                  </Button>
                </div>
              </div>
            </>
          )}
        </CardContent>
      </Card>

      <div className="min-w-0 space-y-4">
        {!caseId ? (
          <EmptyState title="Select a case" />
        ) : detail.isPending ? (
          <TableSkeleton rows={4} />
        ) : detail.error ? (
          <QueryError error={detail.error} title="Could not load case" />
        ) : (
          <>
            <CaseCard
              detail={detail.data}
              policies={policies.data ?? []}
              policy={activePolicy}
              onPolicy={setPolicy}
              strict={strict}
              onStrict={setStrict}
              verdict={simulation.data?.explanation.grade.verdict}
              busy={simulation.isFetching}
            />
            {simulation.isPending ? (
              <TableSkeleton rows={6} />
            ) : simulation.error ? (
              <QueryError error={simulation.error} title="Simulation failed" />
            ) : (
              <TrajectoryInspector
                trajectory={simulation.data.trajectory}
                explanation={simulation.data.explanation}
                idPrefix="explorer"
              />
            )}
          </>
        )}
      </div>
    </div>
  )
}

function CaseCard({
  detail,
  policies,
  policy,
  onPolicy,
  strict,
  onStrict,
  verdict,
  busy,
}: {
  detail: TrajectoryCaseDetail
  policies: PolicyOut[]
  policy: string
  onPolicy: (p: string) => void
  strict: boolean
  onStrict: (s: boolean) => void
  verdict: "pass" | "fail" | "error" | "skip" | undefined
  busy: boolean
}) {
  const c = detail.case
  const byId = new Map(policies.map((p) => [p.id, p]))
  const current = byId.get(policy)
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2 font-mono text-sm">
          {c.id}
          <Badge variant="secondary">{c.pack}</Badge>
          <Badge variant="outline">{c.split}</Badge>
          <Badge variant="outline">{c.difficulty}</Badge>
        </CardTitle>
        <CardDescription className="text-sm text-foreground">{c.input}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap gap-1">
          {c.tags.map((t) => (
            <Badge key={t} variant="outline" className="font-normal">
              {t}
            </Badge>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Select value={policy} onValueChange={onPolicy}>
            <SelectTrigger className="w-72" aria-label="Agent policy">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {detail.policies.map((p) => (
                <SelectItem key={p} value={p}>
                  {p === REFERENCE ? "reference (correct agent)" : p}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button
            variant={strict ? "default" : "outline"}
            size="sm"
            aria-pressed={strict}
            onClick={() => onStrict(!strict)}
          >
            Strict {strict ? "on" : "off"}
          </Button>
          {busy ? (
            <Loader2 className="size-4 animate-spin text-muted-foreground" aria-label="Running" />
          ) : (
            verdict && <VerdictBadge verdict={verdict} />
          )}
        </div>
        {current && (
          <p className="text-xs text-muted-foreground">
            <span className="font-medium text-foreground">{current.id}</span>: {current.description}
            .
            {current.expected_codes.length > 0 && (
              <>
                {" "}
                Expected findings:{" "}
                {current.expected_codes.map((code) => (
                  <code key={code} className="mr-1">
                    {code}
                  </code>
                ))}
              </>
            )}
          </p>
        )}
        <p className="text-xs text-muted-foreground">
          The policy drives the real agent code (prompt, tools, loop, parsing) offline through a
          scripted model client, then the grader scores the recorded trajectory. Strict mode also
          fails the case on major findings.
        </p>
        <div className="grid gap-2 md:grid-cols-2">
          <details className="text-xs">
            <summary className="cursor-pointer text-muted-foreground select-none">
              Expected answer
            </summary>
            <Json value={c.expected_answer} className="mt-1 max-h-64" />
          </details>
          <details className="text-xs">
            <summary className="cursor-pointer text-muted-foreground select-none">
              Trajectory spec ({detail.spec.steps.length} steps, {detail.spec.order.length} order
              rules, {detail.spec.forbidden.length} forbidden)
            </summary>
            <Json value={detail.spec} className="mt-1 max-h-96" />
          </details>
        </div>
      </CardContent>
    </Card>
  )
}
