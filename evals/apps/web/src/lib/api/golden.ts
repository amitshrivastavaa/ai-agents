"use client"

import { keepPreviousData, useQuery } from "@tanstack/react-query"

import { api, unwrap } from "./client"

export interface DatasetKey {
  name: string
  version: string
}

export interface CaseFilters {
  split?: "train" | "dev" | "test" | "holdout"
  category?: string
  difficulty?: "easy" | "medium" | "hard" | "adversarial"
  q?: string
  offset: number
  limit: number
}

export const goldenKeys = {
  datasets: ["golden", "datasets"] as const,
  manifest: (d: DatasetKey) => ["golden", "manifest", d] as const,
  audit: (d: DatasetKey) => ["golden", "audit", d] as const,
  cases: (d: DatasetKey, f: CaseFilters) => ["golden", "cases", d, f] as const,
  baselines: (dataset?: string) => ["golden", "baselines", { dataset }] as const,
  baseline: (runId: string) => ["golden", "baseline", runId] as const,
  diff: (a: string, b: string) => ["golden", "diff", a, b] as const,
}

const path = (d: DatasetKey) => ({ path: { name: d.name, version: d.version } })

export function useDatasets() {
  return useQuery({
    queryKey: goldenKeys.datasets,
    queryFn: async () => unwrap(await api.GET("/api/v1/golden/datasets")),
  })
}

export function useManifest(d: DatasetKey | undefined) {
  return useQuery({
    queryKey: goldenKeys.manifest(d ?? { name: "", version: "" }),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/golden/datasets/{name}/{version}", { params: path(d!) })),
    enabled: !!d,
  })
}

export function useAudit(d: DatasetKey | undefined) {
  return useQuery({
    queryKey: goldenKeys.audit(d ?? { name: "", version: "" }),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/golden/datasets/{name}/{version}/audit", { params: path(d!) })),
    enabled: !!d,
  })
}

export function useCases(d: DatasetKey | undefined, filters: CaseFilters) {
  return useQuery({
    queryKey: goldenKeys.cases(d ?? { name: "", version: "" }, filters),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/golden/datasets/{name}/{version}/cases", {
          params: { ...path(d!), query: { ...filters, q: filters.q || undefined } },
        }),
      ),
    enabled: !!d,
    placeholderData: keepPreviousData,
  })
}

export function useBaselines(dataset?: string) {
  return useQuery({
    queryKey: goldenKeys.baselines(dataset),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/golden/baselines", { params: { query: { dataset } } })),
  })
}

export function useBaseline(runId: string | undefined) {
  return useQuery({
    queryKey: goldenKeys.baseline(runId ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/golden/baselines/{run_id}", {
          params: { path: { run_id: runId! } },
        }),
      ),
    enabled: !!runId,
  })
}

export function useDiff(a: string | undefined, b: string | undefined) {
  return useQuery({
    queryKey: goldenKeys.diff(a ?? "", b ?? ""),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/golden/diff", { params: { query: { a: a!, b: b! } } })),
    enabled: !!a && !!b && a !== b,
  })
}
