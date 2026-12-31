"use client"

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { api, ApiError, type ChaosOutcomeClass, type ChaosRunIn, unwrap } from "./client"

export interface CaseQuery {
  outcome?: ChaosOutcomeClass
  code?: string
  pack?: "compliance" | "procurement"
}

export const chaosKeys = {
  catalogue: ["chaos-harness", "catalogue"] as const,
  runs: ["chaos-harness", "runs"] as const,
  run: (id: string) => ["chaos-harness", "run", id] as const,
  cases: (id: string, q: CaseQuery) => ["chaos-harness", "run", id, "cases", q] as const,
  case: (id: string, caseId: string) => ["chaos-harness", "run", id, "case", caseId] as const,
  selftest: ["chaos-harness", "selftest"] as const,
}

export function useChaosCatalogue() {
  return useQuery({
    queryKey: chaosKeys.catalogue,
    queryFn: async () => unwrap(await api.GET("/api/v1/chaos-harness/catalogue")),
    staleTime: Infinity,
  })
}

export function useChaosRuns() {
  return useQuery({
    queryKey: chaosKeys.runs,
    queryFn: async () => unwrap(await api.GET("/api/v1/chaos-harness/runs")),
  })
}

export function useChaosRun(runId: string | undefined) {
  return useQuery({
    queryKey: chaosKeys.run(runId ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/chaos-harness/runs/{run_id}", {
          params: { path: { run_id: runId! } },
        }),
      ),
    enabled: !!runId,
    staleTime: Infinity, // a saved run never changes
  })
}

export function useChaosCases(runId: string | undefined, q: CaseQuery) {
  return useQuery({
    queryKey: chaosKeys.cases(runId ?? "", q),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/chaos-harness/runs/{run_id}/cases", {
          params: { path: { run_id: runId! }, query: q },
        }),
      ),
    enabled: !!runId,
    staleTime: Infinity,
  })
}

export function useChaosCase(runId: string | undefined, caseId: string | undefined) {
  return useQuery({
    queryKey: chaosKeys.case(runId ?? "", caseId ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/chaos-harness/runs/{run_id}/cases/{case_id}", {
          params: { path: { run_id: runId!, case_id: caseId! } },
        }),
      ),
    enabled: !!runId && !!caseId,
    staleTime: Infinity,
  })
}

/** Run the agents on a healthy and a hostile backend (offline; seconds for the suite). */
export function useStartChaosRun() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: Partial<ChaosRunIn>) =>
      unwrap(await api.POST("/api/v1/chaos-harness/runs", { body: body as ChaosRunIn })),
    onSuccess: (report) => {
      qc.setQueryData(chaosKeys.run(report.run.run_id), report)
      return qc.invalidateQueries({ queryKey: chaosKeys.runs })
    },
  })
}

/** The last saved self-test, or `null` when none has been run yet. */
export function useChaosSelfTest() {
  return useQuery({
    queryKey: chaosKeys.selftest,
    queryFn: async () => {
      try {
        return unwrap(await api.GET("/api/v1/chaos-harness/selftest"))
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null
        throw e
      }
    },
  })
}

export function useRunChaosSelfTest() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/v1/chaos-harness/selftest/run")),
    onSuccess: (data) => qc.setQueryData(chaosKeys.selftest, data),
  })
}
