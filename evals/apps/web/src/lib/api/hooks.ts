"use client"

import { useQuery } from "@tanstack/react-query"

import { api, unwrap } from "./client"

export const queryKeys = {
  health: ["health"] as const,
  runs: (project?: string) => ["runs", { project }] as const,
  run: (runId: string) => ["run", runId] as const,
  results: (runId: string) => ["run", runId, "results"] as const,
}

export function useHealth() {
  return useQuery({
    queryKey: queryKeys.health,
    queryFn: async () => unwrap(await api.GET("/api/v1/health")),
    refetchInterval: 30_000,
    retry: 1,
  })
}

export function useRuns(project?: string) {
  return useQuery({
    queryKey: queryKeys.runs(project),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/runs", { params: { query: { project, limit: 50 } } })),
  })
}

export function useRun(runId: string) {
  return useQuery({
    queryKey: queryKeys.run(runId),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/runs/{run_id}", { params: { path: { run_id: runId } } })),
  })
}

export function useRunResults(runId: string) {
  return useQuery({
    queryKey: queryKeys.results(runId),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/runs/{run_id}/results", { params: { path: { run_id: runId } } }),
      ),
  })
}
