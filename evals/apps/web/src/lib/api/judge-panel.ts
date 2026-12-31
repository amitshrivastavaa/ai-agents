"use client"

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { api, type JpRunRequest, unwrap } from "./client"

export const panelKeys = {
  all: ["judge-panel"] as const,
  overview: ["judge-panel", "overview"] as const,
  runs: ["judge-panel", "runs"] as const,
  run: (id: string) => ["judge-panel", "run", id] as const,
  cells: (id: string, f: CellFilters) => ["judge-panel", "run", id, "cells", f] as const,
  queue: (id: string, f: QueueFilters) => ["judge-panel", "run", id, "queue", f] as const,
  pairs: (id: string, f: PairFilters) => ["judge-panel", "run", id, "pairs", f] as const,
  item: (id: string, item: string) => ["judge-panel", "run", id, "item", item] as const,
  selftest: ["judge-panel", "selftest"] as const,
}

export type CellShow = "all" | "flagged" | "wrong" | "agree"
export interface CellFilters {
  criterion?: string
  split?: "calibration" | "test"
  show?: CellShow
  offset?: number
  limit?: number
}

export interface QueueFilters {
  split?: "calibration" | "test"
  offset?: number
  limit?: number
}

export type PairShow = "all" | "inconsistent" | "disagreement" | "wrong"
export interface PairFilters {
  kind?: "quality" | "verbosity"
  show?: PairShow
  offset?: number
  limit?: number
}

export function usePanelOverview() {
  return useQuery({
    queryKey: panelKeys.overview,
    queryFn: async () => unwrap(await api.GET("/api/v1/judge-panel/overview")),
  })
}

export function usePanelRuns() {
  return useQuery({
    queryKey: panelKeys.runs,
    queryFn: async () => unwrap(await api.GET("/api/v1/judge-panel/runs")),
  })
}

export function usePanelRun(id: string | undefined) {
  return useQuery({
    queryKey: panelKeys.run(id ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/judge-panel/runs/{run_id}", {
          params: { path: { run_id: id! } },
        }),
      ),
    enabled: !!id,
    staleTime: Infinity, // a stored run never changes
  })
}

export function usePanelCells(id: string | undefined, filters: CellFilters) {
  return useQuery({
    queryKey: panelKeys.cells(id ?? "", filters),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/judge-panel/runs/{run_id}/cells", {
          params: { path: { run_id: id! }, query: filters },
        }),
      ),
    enabled: !!id,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
  })
}

export function usePanelQueue(id: string | undefined, filters: QueueFilters) {
  return useQuery({
    queryKey: panelKeys.queue(id ?? "", filters),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/judge-panel/runs/{run_id}/queue", {
          params: { path: { run_id: id! }, query: filters },
        }),
      ),
    enabled: !!id,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
  })
}

export function usePanelPairs(id: string | undefined, filters: PairFilters) {
  return useQuery({
    queryKey: panelKeys.pairs(id ?? "", filters),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/judge-panel/runs/{run_id}/pairs", {
          params: { path: { run_id: id! }, query: filters },
        }),
      ),
    enabled: !!id,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
  })
}

export function usePanelItem(id: string | undefined, itemId: string | undefined) {
  return useQuery({
    queryKey: panelKeys.item(id ?? "", itemId ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/judge-panel/runs/{run_id}/items/{item_id}", {
          params: { path: { run_id: id!, item_id: itemId! } },
        }),
      ),
    enabled: !!id && !!itemId,
    staleTime: Infinity,
  })
}

export function usePanelSelfTest() {
  return useQuery({
    queryKey: panelKeys.selftest,
    queryFn: async () => {
      const res = await api.GET("/api/v1/judge-panel/selftest")
      if (res.response.status === 404) return null
      return unwrap(res)
    },
  })
}

export function useRunPanel() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: JpRunRequest) =>
      unwrap(await api.POST("/api/v1/judge-panel/runs", { body })),
    onSuccess: (run) => {
      qc.setQueryData(panelKeys.run(run.id), run)
      void qc.invalidateQueries({ queryKey: panelKeys.runs })
      void qc.invalidateQueries({ queryKey: panelKeys.overview })
    },
  })
}

export function useRunPanelSelfTest() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/v1/judge-panel/selftest/run")),
    onSuccess: (r) => {
      qc.setQueryData(panelKeys.selftest, r)
      void qc.invalidateQueries({ queryKey: panelKeys.overview })
    },
  })
}

/** The stored run's labels as JSONL, in Project 08's judge-label format. */
export function exportUrl(id: string, judgesOnly = false) {
  return `/api/v1/judge-panel/runs/${id}/export${judgesOnly ? "?judges_only=true" : ""}`
}
