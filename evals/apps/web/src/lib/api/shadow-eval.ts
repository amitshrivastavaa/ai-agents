"use client"

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { api, type ShCalibrationRequest, type ShExperimentRequest, unwrap } from "./client"

export const shadowKeys = {
  all: ["shadow-eval"] as const,
  overview: ["shadow-eval", "overview"] as const,
  experiments: ["shadow-eval", "experiments"] as const,
  experiment: (id: string) => ["shadow-eval", "experiment", id] as const,
  pairs: (id: string, filters: PairFilters) =>
    ["shadow-eval", "experiment", id, "pairs", filters] as const,
  example: (id: string, index: number) =>
    ["shadow-eval", "experiment", id, "example", index] as const,
  calibration: ["shadow-eval", "calibration"] as const,
  selftest: ["shadow-eval", "selftest"] as const,
}

export type PairOutcomeFilter = "all" | "win" | "loss" | "tie" | "ungradeable" | "disagree"

export interface PairFilters {
  outcome?: PairOutcomeFilter
  failure?: string
  arm?: "prod" | "shadow"
  judged?: boolean
  with_trajectories?: boolean
  offset?: number
  limit?: number
}

export function useShadowOverview() {
  return useQuery({
    queryKey: shadowKeys.overview,
    queryFn: async () => unwrap(await api.GET("/api/v1/shadow-eval/overview")),
  })
}

export function useShadowExperiments() {
  return useQuery({
    queryKey: shadowKeys.experiments,
    queryFn: async () => unwrap(await api.GET("/api/v1/shadow-eval/experiments")),
  })
}

export function useShadowExperiment(id: string | undefined) {
  return useQuery({
    queryKey: shadowKeys.experiment(id ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/shadow-eval/experiments/{experiment_id}", {
          params: { path: { experiment_id: id! } },
        }),
      ),
    enabled: !!id,
    staleTime: Infinity, // a stored experiment never changes
  })
}

export function useShadowPairs(id: string | undefined, filters: PairFilters) {
  return useQuery({
    queryKey: shadowKeys.pairs(id ?? "", filters),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/shadow-eval/experiments/{experiment_id}/pairs", {
          params: { path: { experiment_id: id! }, query: filters },
        }),
      ),
    enabled: !!id,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
  })
}

/** Stored trajectories exist only for kept disagreements (``has_trajectories``). */
export function useShadowExample(id: string | undefined, index: number | undefined) {
  return useQuery({
    queryKey: shadowKeys.example(id ?? "", index ?? -1),
    queryFn: async () =>
      unwrap(
        await api.GET(
          "/api/v1/shadow-eval/experiments/{experiment_id}/pairs/{index}/trajectories",
          {
            params: { path: { experiment_id: id!, index: index! } },
          },
        ),
      ),
    enabled: !!id && index != null,
    staleTime: Infinity,
  })
}

export function useShadowCalibration() {
  return useQuery({
    queryKey: shadowKeys.calibration,
    queryFn: async () => {
      const res = await api.GET("/api/v1/shadow-eval/calibration")
      if (res.response.status === 404) return null
      return unwrap(res)
    },
  })
}

export function useShadowSelfTest() {
  return useQuery({
    queryKey: shadowKeys.selftest,
    queryFn: async () => {
      const res = await api.GET("/api/v1/shadow-eval/selftest")
      if (res.response.status === 404) return null
      return unwrap(res)
    },
  })
}

export function useRunExperiment() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: ShExperimentRequest) =>
      unwrap(await api.POST("/api/v1/shadow-eval/experiments", { body })),
    onSuccess: (exp) => {
      qc.setQueryData(shadowKeys.experiment(exp.id), exp)
      void qc.invalidateQueries({ queryKey: shadowKeys.experiments })
      void qc.invalidateQueries({ queryKey: shadowKeys.overview })
    },
  })
}

export function useRunCalibration() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: ShCalibrationRequest) =>
      unwrap(await api.POST("/api/v1/shadow-eval/calibration/run", { body })),
    onSuccess: (r) => {
      qc.setQueryData(shadowKeys.calibration, r)
      void qc.invalidateQueries({ queryKey: shadowKeys.overview })
    },
  })
}

export function useRunShadowSelfTest() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/api/v1/shadow-eval/selftest/run", { params: { query: { quick: true } } }),
      ),
    onSuccess: (r) => {
      qc.setQueryData(shadowKeys.selftest, r)
      void qc.invalidateQueries({ queryKey: shadowKeys.experiments })
      void qc.invalidateQueries({ queryKey: shadowKeys.overview })
    },
  })
}
