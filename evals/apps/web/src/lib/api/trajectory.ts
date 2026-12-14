"use client"

import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query"

import { api, type Trajectory, unwrap } from "./client"

export type Pack = "compliance" | "procurement"
export type SuiteSplit = "dev" | "test"

export interface TrajectoryCaseFilters {
  pack?: Pack
  split?: SuiteSplit
  difficulty?: "easy" | "medium" | "hard" | "adversarial"
  tag?: string
  q?: string
  offset: number
  limit: number
}

export const trajectoryKeys = {
  suite: ["trajectory", "suite"] as const,
  cases: (f: TrajectoryCaseFilters) => ["trajectory", "cases", f] as const,
  case: (id: string) => ["trajectory", "case", id] as const,
  policies: ["trajectory", "policies"] as const,
  selftest: (split?: SuiteSplit) => ["trajectory", "selftest", { split }] as const,
  runs: ["trajectory", "runs"] as const,
  run: (id: string) => ["trajectory", "run", id] as const,
  runCases: (id: string) => ["trajectory", "run", id, "cases"] as const,
  runCase: (id: string, caseId: string) => ["trajectory", "run", id, "case", caseId] as const,
}

export function useSuite() {
  return useQuery({
    queryKey: trajectoryKeys.suite,
    queryFn: async () => unwrap(await api.GET("/api/v1/trajectory/suite")),
  })
}

export function useTrajectoryCases(filters: TrajectoryCaseFilters) {
  return useQuery({
    queryKey: trajectoryKeys.cases(filters),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/trajectory/suite/cases", {
          params: { query: { ...filters, q: filters.q || undefined } },
        }),
      ),
    placeholderData: keepPreviousData,
  })
}

export function useTrajectoryCase(caseId: string | undefined) {
  return useQuery({
    queryKey: trajectoryKeys.case(caseId ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/trajectory/suite/cases/{case_id}", {
          params: { path: { case_id: caseId! } },
        }),
      ),
    enabled: !!caseId,
  })
}

export function usePolicies() {
  return useQuery({
    queryKey: trajectoryKeys.policies,
    queryFn: async () => unwrap(await api.GET("/api/v1/trajectory/policies")),
    staleTime: Infinity,
  })
}

/**
 * Run one scripted policy (the reference agent, or a seeded fault) against a
 * case through the real agent code and grade it. Deterministic and offline.
 */
export function useSimulation(caseId: string | undefined, policy: string, strict: boolean) {
  return useQuery({
    queryKey: ["trajectory", "simulate", caseId, policy, strict] as const,
    queryFn: async () =>
      unwrap(
        await api.POST("/api/v1/trajectory/simulate", {
          body: { case_id: caseId!, policy, strict },
        }),
      ),
    enabled: !!caseId && !!policy,
    staleTime: Infinity,
    retry: false,
  })
}

/** Grade an externally recorded trajectory (e.g. a pasted JSON export). */
export function useGradeTrajectory() {
  return useMutation({
    mutationFn: async (body: { case_id: string; trajectory: Trajectory; strict: boolean }) =>
      unwrap(await api.POST("/api/v1/trajectory/grade", { body })),
  })
}

export function useSelfTest(split?: SuiteSplit) {
  return useQuery({
    queryKey: trajectoryKeys.selftest(split),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/trajectory/selftest", { params: { query: { split } } })),
    staleTime: Infinity,
  })
}

export function useTrajectoryRuns() {
  return useQuery({
    queryKey: trajectoryKeys.runs,
    queryFn: async () => unwrap(await api.GET("/api/v1/trajectory/runs")),
  })
}

export function useRunCases(runId: string | undefined) {
  return useQuery({
    queryKey: trajectoryKeys.runCases(runId ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/trajectory/runs/{run_id}/cases", {
          params: { path: { run_id: runId! } },
        }),
      ),
    enabled: !!runId,
  })
}

export function useRunCase(runId: string | undefined, caseId: string | undefined) {
  return useQuery({
    queryKey: trajectoryKeys.runCase(runId ?? "", caseId ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/trajectory/runs/{run_id}/cases/{case_id}", {
          params: { path: { run_id: runId!, case_id: caseId! } },
        }),
      ),
    enabled: !!runId && !!caseId,
  })
}
