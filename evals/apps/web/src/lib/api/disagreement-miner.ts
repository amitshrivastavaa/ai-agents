"use client"

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { api, type DmIngestIn, type DmStudyIn, type DmSyntheticIn, unwrap } from "./client"

export const minerKeys = {
  all: ["disagreement-miner"] as const,
  overview: ["disagreement-miner", "overview"] as const,
  datasets: ["disagreement-miner", "datasets"] as const,
  dataset: (id: string) => ["disagreement-miner", "dataset", id] as const,
  studies: ["disagreement-miner", "studies"] as const,
  study: (id: string) => ["disagreement-miner", "study", id] as const,
  rows: (id: string, filters: DisagreementFilters) =>
    ["disagreement-miner", "study", id, "rows", filters] as const,
  item: (id: string, item: string) => ["disagreement-miner", "study", id, "item", item] as const,
  selftest: ["disagreement-miner", "selftest"] as const,
}

export interface DisagreementFilters {
  criterion?: string
  split?: "mining" | "validation" | "test"
  change?: "all" | "fixed" | "remaining" | "introduced" | "split"
  cluster?: string
  q?: string
  offset?: number
  limit?: number
}

export function useMinerOverview() {
  return useQuery({
    queryKey: minerKeys.overview,
    queryFn: async () => unwrap(await api.GET("/api/v1/disagreement-miner/overview")),
  })
}

export function useMinerDatasets() {
  return useQuery({
    queryKey: minerKeys.datasets,
    queryFn: async () => unwrap(await api.GET("/api/v1/disagreement-miner/datasets")),
  })
}

export function useMinerDataset(id: string | undefined) {
  return useQuery({
    queryKey: minerKeys.dataset(id ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/disagreement-miner/datasets/{labelset_id}", {
          params: { path: { labelset_id: id! } },
        }),
      ),
    enabled: !!id,
    staleTime: Infinity,
  })
}

export function useMinerStudies() {
  return useQuery({
    queryKey: minerKeys.studies,
    queryFn: async () => unwrap(await api.GET("/api/v1/disagreement-miner/studies")),
  })
}

export function useMinerStudy(id: string | undefined) {
  return useQuery({
    queryKey: minerKeys.study(id ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/disagreement-miner/studies/{study_id}", {
          params: { path: { study_id: id! } },
        }),
      ),
    enabled: !!id,
    staleTime: Infinity, // a saved study never changes
  })
}

export function useMinerDisagreements(id: string | undefined, filters: DisagreementFilters) {
  return useQuery({
    queryKey: minerKeys.rows(id ?? "", filters),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/disagreement-miner/studies/{study_id}/disagreements", {
          params: { path: { study_id: id! }, query: filters },
        }),
      ),
    enabled: !!id,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
  })
}

export function useMinerItem(id: string | undefined, itemId: string | undefined) {
  return useQuery({
    queryKey: minerKeys.item(id ?? "", itemId ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/disagreement-miner/studies/{study_id}/item", {
          params: { path: { study_id: id! }, query: { item_id: itemId! } },
        }),
      ),
    enabled: !!id && !!itemId,
    staleTime: Infinity,
  })
}

export function useMinerSelfTest() {
  return useQuery({
    queryKey: minerKeys.selftest,
    queryFn: async () => {
      const res = await api.GET("/api/v1/disagreement-miner/selftest")
      if (res.response.status === 404) return null
      return unwrap(res)
    },
  })
}

export function useRunStudy() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: DmStudyIn) =>
      unwrap(await api.POST("/api/v1/disagreement-miner/studies", { body })),
    onSuccess: (study) => {
      qc.setQueryData(minerKeys.study(study.id), study)
      void qc.invalidateQueries({ queryKey: minerKeys.studies })
      void qc.invalidateQueries({ queryKey: minerKeys.overview })
      void qc.invalidateQueries({ queryKey: minerKeys.datasets })
    },
  })
}

export function useCreateSynthetic() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: DmSyntheticIn) =>
      unwrap(await api.POST("/api/v1/disagreement-miner/datasets/synthetic", { body })),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: minerKeys.datasets })
      void qc.invalidateQueries({ queryKey: minerKeys.overview })
    },
  })
}

export function useIngest() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: DmIngestIn) =>
      unwrap(await api.POST("/api/v1/disagreement-miner/datasets/ingest", { body })),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: minerKeys.datasets })
      void qc.invalidateQueries({ queryKey: minerKeys.overview })
    },
  })
}

export async function exportDataset(id: string, format: "native" | "csv" | "label-studio") {
  return unwrap(
    await api.GET("/api/v1/disagreement-miner/datasets/{labelset_id}/export", {
      params: { path: { labelset_id: id }, query: { format } },
    }),
  )
}

export function useRunMinerSelfTest() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/v1/disagreement-miner/selftest/run")),
    onSuccess: (report) => {
      qc.setQueryData(minerKeys.selftest, report)
      void qc.invalidateQueries({ queryKey: minerKeys.overview })
    },
  })
}
