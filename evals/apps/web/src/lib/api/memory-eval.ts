"use client"

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import {
  api,
  ApiError,
  type MemoryConversationRow,
  type MemoryOutcome,
  type MemoryRunIn,
  unwrap,
} from "./client"

export interface ConversationQuery {
  kind?: MemoryConversationRow["kind"]
  family?: MemoryConversationRow["family"]
  condition?: MemoryConversationRow["condition"]
  probe_outcome?: MemoryOutcome
  violated?: boolean
}

export interface ScenarioQuery {
  kind?: MemoryConversationRow["kind"]
  family?: MemoryConversationRow["family"]
  condition?: MemoryConversationRow["condition"]
}

export const memoryKeys = {
  catalogue: ["memory-eval", "catalogue"] as const,
  scenarios: (q: ScenarioQuery) => ["memory-eval", "scenarios", q] as const,
  scenario: (id: string) => ["memory-eval", "scenario", id] as const,
  runs: ["memory-eval", "runs"] as const,
  run: (id: string) => ["memory-eval", "run", id] as const,
  conversations: (id: string, q: ConversationQuery) =>
    ["memory-eval", "run", id, "conversations", q] as const,
  conversation: (id: string, scenarioId: string) =>
    ["memory-eval", "run", id, "conversation", scenarioId] as const,
  selftest: ["memory-eval", "selftest"] as const,
}

export function useMemoryCatalogue() {
  return useQuery({
    queryKey: memoryKeys.catalogue,
    queryFn: async () => unwrap(await api.GET("/api/v1/memory-eval/catalogue")),
    staleTime: Infinity,
  })
}

export function useMemoryScenarios(q: ScenarioQuery) {
  return useQuery({
    queryKey: memoryKeys.scenarios(q),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/memory-eval/scenarios", { params: { query: q } })),
    staleTime: Infinity, // the suite is fixed for a given version
  })
}

export function useMemoryScenario(scenarioId: string | undefined) {
  return useQuery({
    queryKey: memoryKeys.scenario(scenarioId ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/memory-eval/scenarios/{scenario_id}", {
          params: { path: { scenario_id: scenarioId! } },
        }),
      ),
    enabled: !!scenarioId,
    staleTime: Infinity,
  })
}

export function useMemoryRuns() {
  return useQuery({
    queryKey: memoryKeys.runs,
    queryFn: async () => unwrap(await api.GET("/api/v1/memory-eval/runs")),
  })
}

export function useMemoryRun(runId: string | undefined) {
  return useQuery({
    queryKey: memoryKeys.run(runId ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/memory-eval/runs/{run_id}", {
          params: { path: { run_id: runId! } },
        }),
      ),
    enabled: !!runId,
    staleTime: Infinity, // a saved run never changes
  })
}

export function useMemoryConversations(runId: string | undefined, q: ConversationQuery) {
  return useQuery({
    queryKey: memoryKeys.conversations(runId ?? "", q),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/memory-eval/runs/{run_id}/conversations", {
          params: { path: { run_id: runId! }, query: q },
        }),
      ),
    enabled: !!runId,
    staleTime: Infinity,
  })
}

export function useMemoryConversation(runId: string | undefined, scenarioId: string | undefined) {
  return useQuery({
    queryKey: memoryKeys.conversation(runId ?? "", scenarioId ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/memory-eval/runs/{run_id}/conversations/{scenario_id}", {
          params: { path: { run_id: runId!, scenario_id: scenarioId! } },
        }),
      ),
    enabled: !!runId && !!scenarioId,
    staleTime: Infinity,
  })
}

/** Drive a brain through the suite (offline and deterministic; seconds for all 240). */
export function useStartMemoryRun() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: Partial<MemoryRunIn>) =>
      unwrap(await api.POST("/api/v1/memory-eval/runs", { body: body as MemoryRunIn })),
    onSuccess: (report) => {
      qc.setQueryData(memoryKeys.run(report.run.run_id), report)
      return qc.invalidateQueries({ queryKey: memoryKeys.runs })
    },
  })
}

/** The last saved self-test, or `null` when none has been run yet. */
export function useMemorySelfTest() {
  return useQuery({
    queryKey: memoryKeys.selftest,
    queryFn: async () => {
      try {
        return unwrap(await api.GET("/api/v1/memory-eval/selftest"))
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null
        throw e
      }
    },
  })
}

export function useRunMemorySelfTest() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/v1/memory-eval/selftest/run")),
    onSuccess: (data) => qc.setQueryData(memoryKeys.selftest, data),
  })
}
