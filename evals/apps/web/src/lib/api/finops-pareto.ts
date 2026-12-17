"use client"

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { api, type FpSweepRequest, unwrap } from "./client"

export const finopsKeys = {
  all: ["finops-pareto"] as const,
  overview: ["finops-pareto", "overview"] as const,
  sweeps: ["finops-pareto", "sweeps"] as const,
  sweep: (id: string) => ["finops-pareto", "sweep", id] as const,
  selection: (id: string, target: number, objective: Objective) =>
    ["finops-pareto", "sweep", id, "select", target, objective] as const,
  cases: (id: string, filters: CaseFilters) =>
    ["finops-pareto", "sweep", id, "cases", filters] as const,
  selftest: ["finops-pareto", "selftest"] as const,
}

export type Objective = "cost_per_task" | "cost_per_correct_task"

export interface CaseFilters {
  show?: "all" | "split" | "all_wrong" | "failures"
  stratum?: string
  wrong_for?: string
  offset?: number
  limit?: number
}

const BASE = "/api/v1/finops-pareto"

/** Same-origin download links for a sweep's exports. */
export const exportUrl = (
  id: string,
  file: "frontier.json" | "frontier.csv" | "cases.csv" | "frontier.png",
) => `${BASE}/sweeps/${id}/${file}`

export function useFinopsOverview() {
  return useQuery({
    queryKey: finopsKeys.overview,
    queryFn: async () => unwrap(await api.GET("/api/v1/finops-pareto/overview")),
  })
}

export function useFinopsSweeps() {
  return useQuery({
    queryKey: finopsKeys.sweeps,
    queryFn: async () => unwrap(await api.GET("/api/v1/finops-pareto/sweeps")),
  })
}

export function useFinopsSweep(id: string | undefined) {
  return useQuery({
    queryKey: finopsKeys.sweep(id ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/finops-pareto/sweeps/{sweep_id}", {
          params: { path: { sweep_id: id! } },
        }),
      ),
    enabled: !!id,
    staleTime: Infinity, // a stored sweep never changes
  })
}

/** Re-selection at another target: pure arithmetic on the stored sweep, no model calls. */
export function useFinopsSelection(
  id: string | undefined,
  target: number,
  objective: Objective,
  enabled: boolean,
) {
  return useQuery({
    queryKey: finopsKeys.selection(id ?? "", target, objective),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/finops-pareto/sweeps/{sweep_id}/select", {
          params: { path: { sweep_id: id! }, query: { target, objective } },
        }),
      ),
    enabled: !!id && enabled,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
  })
}

export function useFinopsCases(id: string | undefined, filters: CaseFilters) {
  return useQuery({
    queryKey: finopsKeys.cases(id ?? "", filters),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/finops-pareto/sweeps/{sweep_id}/cases", {
          params: { path: { sweep_id: id! }, query: filters },
        }),
      ),
    enabled: !!id,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
  })
}

export function useFinopsSelfTest() {
  return useQuery({
    queryKey: finopsKeys.selftest,
    queryFn: async () => {
      const res = await api.GET("/api/v1/finops-pareto/selftest")
      if (res.response.status === 404) return null
      return unwrap(res)
    },
  })
}

export function useRunSweep() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: FpSweepRequest) =>
      unwrap(await api.POST("/api/v1/finops-pareto/sweeps", { body })),
    onSuccess: (sweep) => {
      qc.setQueryData(finopsKeys.sweep(sweep.id), sweep)
      void qc.invalidateQueries({ queryKey: finopsKeys.sweeps })
      void qc.invalidateQueries({ queryKey: finopsKeys.overview })
    },
  })
}

export function useRunFinopsSelfTest() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/v1/finops-pareto/selftest/run")),
    onSuccess: (r) => {
      qc.setQueryData(finopsKeys.selftest, r)
      void qc.invalidateQueries({ queryKey: finopsKeys.overview })
    },
  })
}
