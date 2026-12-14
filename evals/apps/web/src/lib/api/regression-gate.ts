"use client"

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { api, ApiError, unwrap } from "./client"

export type CaseFilter = "all" | "changed" | "regressed"

export const gateKeys = {
  golden: ["regression-gate", "golden"] as const,
  policy: ["regression-gate", "policy"] as const,
  mutations: ["regression-gate", "mutations"] as const,
  selftest: ["regression-gate", "selftest"] as const,
  checks: ["regression-gate", "checks"] as const,
  check: (id: string) => ["regression-gate", "check", id] as const,
  cases: (id: string, only: CaseFilter) => ["regression-gate", "check", id, "cases", only] as const,
  case: (id: string, caseId: string) => ["regression-gate", "check", id, "case", caseId] as const,
}

export function useGolden() {
  return useQuery({
    queryKey: gateKeys.golden,
    queryFn: async () => unwrap(await api.GET("/api/v1/regression-gate/golden")),
    staleTime: 60_000,
  })
}

export function useGatePolicy() {
  return useQuery({
    queryKey: gateKeys.policy,
    queryFn: async () => unwrap(await api.GET("/api/v1/regression-gate/policy")),
    staleTime: 60_000,
  })
}

export function useMutations() {
  return useQuery({
    queryKey: gateKeys.mutations,
    queryFn: async () => unwrap(await api.GET("/api/v1/regression-gate/mutations")),
    staleTime: Infinity,
  })
}

/** The last saved self-test, or `null` when none has been run yet. */
export function useGateSelfTest() {
  return useQuery({
    queryKey: gateKeys.selftest,
    queryFn: async () => {
      try {
        return unwrap(await api.GET("/api/v1/regression-gate/selftest"))
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null
        throw e
      }
    },
  })
}

export function useRunGateSelfTest() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/v1/regression-gate/selftest/run")),
    onSuccess: (data) => qc.setQueryData(gateKeys.selftest, data),
  })
}

export function useChecks() {
  return useQuery({
    queryKey: gateKeys.checks,
    queryFn: async () => unwrap(await api.GET("/api/v1/regression-gate/checks")),
  })
}

export function useCheck(checkId: string | undefined) {
  return useQuery({
    queryKey: gateKeys.check(checkId ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/regression-gate/checks/{check_id}", {
          params: { path: { check_id: checkId! } },
        }),
      ),
    enabled: !!checkId,
    staleTime: Infinity, // a saved check never changes
  })
}

export function useCheckCases(checkId: string | undefined, only: CaseFilter) {
  return useQuery({
    queryKey: gateKeys.cases(checkId ?? "", only),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/regression-gate/checks/{check_id}/cases", {
          params: { path: { check_id: checkId! }, query: { only } },
        }),
      ),
    enabled: !!checkId,
    staleTime: Infinity,
  })
}

export function useCheckCase(checkId: string | undefined, caseId: string | undefined) {
  return useQuery({
    queryKey: gateKeys.case(checkId ?? "", caseId ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/regression-gate/checks/{check_id}/cases/{case_id}", {
          params: { path: { check_id: checkId!, case_id: caseId! } },
        }),
      ),
    enabled: !!checkId && !!caseId,
    staleTime: Infinity,
  })
}

export interface RunCheckInput {
  label: string
  strict: boolean
  repeats: number
  threshold?: number | null
}

/** Gate the API server's working tree now (offline cassette replay, a few seconds). */
export function useRunCheck() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: RunCheckInput) =>
      unwrap(await api.POST("/api/v1/regression-gate/checks/run", { body })),
    onSuccess: (report) => {
      qc.setQueryData(gateKeys.check(report.check_id), report)
      return qc.invalidateQueries({ queryKey: gateKeys.checks })
    },
  })
}
