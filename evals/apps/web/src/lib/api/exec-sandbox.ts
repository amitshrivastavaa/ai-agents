"use client"

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { api, ApiError, type EsGradeIn, type EsRunIn, unwrap } from "./client"

export const execKeys = {
  overview: ["exec-sandbox", "overview"] as const,
  tasks: ["exec-sandbox", "tasks"] as const,
  task: (id: string) => ["exec-sandbox", "task", id] as const,
  runs: ["exec-sandbox", "runs"] as const,
  run: (id: string) => ["exec-sandbox", "run", id] as const,
  grade: (run: string, candidate: string) =>
    ["exec-sandbox", "run", run, "grade", candidate] as const,
  escapes: ["exec-sandbox", "escapes"] as const,
  escape: (id: string) => ["exec-sandbox", "escape", id] as const,
  selftest: ["exec-sandbox", "selftest"] as const,
}

export function useExecOverview() {
  return useQuery({
    queryKey: execKeys.overview,
    queryFn: async () => unwrap(await api.GET("/api/v1/exec-sandbox/overview")),
  })
}

export function useExecTasks() {
  return useQuery({
    queryKey: execKeys.tasks,
    queryFn: async () => unwrap(await api.GET("/api/v1/exec-sandbox/tasks")),
    staleTime: Infinity,
  })
}

export function useExecTask(id: string | undefined) {
  return useQuery({
    queryKey: execKeys.task(id ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/exec-sandbox/tasks/{task_id}", {
          params: { path: { task_id: id! } },
        }),
      ),
    enabled: !!id,
    staleTime: Infinity,
  })
}

export function useExecRuns() {
  return useQuery({
    queryKey: execKeys.runs,
    queryFn: async () => unwrap(await api.GET("/api/v1/exec-sandbox/runs")),
  })
}

export function useExecRun(id: string | undefined) {
  return useQuery({
    queryKey: execKeys.run(id ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/exec-sandbox/runs/{run_id}", {
          params: { path: { run_id: id! } },
        }),
      ),
    enabled: !!id,
    staleTime: Infinity, // a saved run never changes
  })
}

export function useExecGradeDetail(runId: string | undefined, candidateId: string | undefined) {
  return useQuery({
    queryKey: execKeys.grade(runId ?? "", candidateId ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/exec-sandbox/runs/{run_id}/grades/{candidate_id}", {
          params: { path: { run_id: runId!, candidate_id: candidateId! } },
        }),
      ),
    enabled: !!runId && !!candidateId,
    staleTime: Infinity,
  })
}

/** Grade a source on one backend; the full pool takes about a minute. */
export function useStartExecRun() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: Partial<EsRunIn>) =>
      unwrap(await api.POST("/api/v1/exec-sandbox/runs", { body: body as EsRunIn })),
    onSuccess: (run) => {
      qc.setQueryData(execKeys.run(run.id), run)
      void qc.invalidateQueries({ queryKey: execKeys.overview })
      return qc.invalidateQueries({ queryKey: execKeys.runs })
    },
  })
}

/** Grade one answer to one task by running it. */
export function useExecGrade() {
  return useMutation({
    mutationFn: async (body: EsGradeIn) =>
      unwrap(await api.POST("/api/v1/exec-sandbox/grade", { body })),
  })
}

export function useExecEscapeReports() {
  return useQuery({
    queryKey: execKeys.escapes,
    queryFn: async () => unwrap(await api.GET("/api/v1/exec-sandbox/escapes")),
  })
}

export function useExecEscapeReport(id: string | undefined) {
  return useQuery({
    queryKey: execKeys.escape(id ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/exec-sandbox/escapes/{report_id}", {
          params: { path: { report_id: id! } },
        }),
      ),
    enabled: !!id,
    staleTime: Infinity,
  })
}

export function useRunExecEscapes() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: { backends?: string[]; tests?: string[] } = {}) =>
      unwrap(
        await api.POST("/api/v1/exec-sandbox/escapes/run", {
          body: body as { backends?: ("docker" | "namespace" | "process")[]; tests?: string[] },
        }),
      ),
    onSuccess: (report) => {
      qc.setQueryData(execKeys.escape(report.id), report)
      void qc.invalidateQueries({ queryKey: execKeys.overview })
      return qc.invalidateQueries({ queryKey: execKeys.escapes })
    },
  })
}

/** The last saved self-test, or `null` when none has been run yet. */
export function useExecSelfTest() {
  return useQuery({
    queryKey: execKeys.selftest,
    queryFn: async () => {
      try {
        return unwrap(await api.GET("/api/v1/exec-sandbox/selftest"))
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null
        throw e
      }
    },
  })
}

export function useRunExecSelfTest() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: { quick: boolean }) =>
      unwrap(await api.POST("/api/v1/exec-sandbox/selftest/run", { body })),
    onSuccess: (report) => {
      qc.setQueryData(execKeys.selftest, report)
      return qc.invalidateQueries({ queryKey: execKeys.overview })
    },
  })
}
