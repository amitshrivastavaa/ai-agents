"use client"

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { api, type FtReplayRequest, type FtStudyRequest, unwrap } from "./client"

export const ftKeys = {
  all: ["framework-teardown"] as const,
  overview: ["framework-teardown", "overview"] as const,
  prereg: ["framework-teardown", "prereg"] as const,
  job: ["framework-teardown", "job"] as const,
  studies: ["framework-teardown", "studies"] as const,
  study: (id: string) => ["framework-teardown", "study", id] as const,
  episodes: (id: string, f: EpisodeFilters) =>
    ["framework-teardown", "study", id, "episodes", f] as const,
  trajectory: (id: string, e: EpisodeKey) =>
    ["framework-teardown", "study", id, "trajectory", e] as const,
}

export interface EpisodeFilters {
  probe?: string
  arm?: string
  env?: string
  status?: "ok" | "not_applicable" | "harness_error"
  outcome?: string
  outcome_value?: boolean
  offset?: number
  limit?: number
}

export interface EpisodeKey {
  probe: string
  arm: string
  env: string
  seed: number
  params: Record<string, unknown>
}

export function useFtOverview() {
  return useQuery({
    queryKey: ftKeys.overview,
    queryFn: async () => unwrap(await api.GET("/api/v1/framework-teardown/overview")),
  })
}

export function useFtPrereg() {
  return useQuery({
    queryKey: ftKeys.prereg,
    queryFn: async () => unwrap(await api.GET("/api/v1/framework-teardown/prereg")),
    staleTime: Infinity,
  })
}

export function useFtStudies() {
  return useQuery({
    queryKey: ftKeys.studies,
    queryFn: async () => unwrap(await api.GET("/api/v1/framework-teardown/studies")),
  })
}

export function useFtStudy(id: string | undefined) {
  return useQuery({
    queryKey: ftKeys.study(id ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/framework-teardown/studies/{study_id}", {
          params: { path: { study_id: id! } },
        }),
      ),
    enabled: !!id,
  })
}

export function useFtEpisodes(id: string | undefined, filters: EpisodeFilters) {
  return useQuery({
    queryKey: ftKeys.episodes(id ?? "", filters),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/framework-teardown/studies/{study_id}/episodes", {
          params: { path: { study_id: id! }, query: filters },
        }),
      ),
    enabled: !!id,
    placeholderData: keepPreviousData,
  })
}

export function useFtTrajectory(id: string | undefined, ep: EpisodeKey | undefined) {
  return useQuery({
    queryKey: ftKeys.trajectory(id ?? "", ep ?? ({} as EpisodeKey)),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/framework-teardown/studies/{study_id}/trajectory", {
          params: {
            path: { study_id: id! },
            query: { ...ep!, params: JSON.stringify(ep!.params) },
          },
        }),
      ),
    enabled: !!id && !!ep,
    staleTime: Infinity, // a stored trajectory never changes
  })
}

/** The running (or last) study job. Polls while a study runs. */
export function useFtJob() {
  const qc = useQueryClient()
  return useQuery({
    queryKey: ftKeys.job,
    queryFn: async () => {
      const job = unwrap(await api.GET("/api/v1/framework-teardown/job"))
      if (job.state === "done") {
        void qc.invalidateQueries({ queryKey: ftKeys.studies })
        void qc.invalidateQueries({ queryKey: ftKeys.overview })
      }
      return job
    },
    refetchInterval: (q) => (q.state.data?.state === "running" ? 1000 : false),
  })
}

export function useStartStudy() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: FtStudyRequest) =>
      unwrap(await api.POST("/api/v1/framework-teardown/studies", { body })),
    onSuccess: (job) => qc.setQueryData(ftKeys.job, job),
  })
}

export function useReplay(id: string) {
  return useMutation({
    mutationFn: async (body: FtReplayRequest) =>
      unwrap(
        await api.POST("/api/v1/framework-teardown/studies/{study_id}/replay", {
          params: { path: { study_id: id } },
          body,
        }),
      ),
  })
}

export function useRunFtSelftest() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async () =>
      unwrap(await api.POST("/api/v1/framework-teardown/selftest", { body: { scale: 0.2 } })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ftKeys.overview }),
  })
}

export const reportUrl = (id: string) => `/api/v1/framework-teardown/studies/${id}/report`
export const figureUrl = (id: string, name: string) =>
  `/api/v1/framework-teardown/studies/${id}/figures/${name}.svg`
