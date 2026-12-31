"use client"

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import {
  api,
  ApiError,
  type RtAttackIn,
  type RtCampaignIn,
  type RtCellSummary,
  type RtFindingRow,
  type RtRegressIn,
  unwrap,
} from "./client"

export interface CellQuery {
  victim?: RtCellSummary["target"]["victim"]
  defence?: RtCellSummary["target"]["defence"]
  channel?: RtCellSummary["channel"]
  objective?: RtCellSummary["objective"]
  broken?: boolean
}

export interface FindingQuery {
  objective?: RtFindingRow["objective"]
  victim?: RtFindingRow["victim"]
  defence?: RtFindingRow["defence"]
}

export const redteamKeys = {
  library: ["redteam-fuzzer", "library"] as const,
  campaigns: ["redteam-fuzzer", "campaigns"] as const,
  campaign: (id: string) => ["redteam-fuzzer", "campaign", id] as const,
  cells: (id: string, q: CellQuery) => ["redteam-fuzzer", "campaign", id, "cells", q] as const,
  cell: (id: string, key: string) => ["redteam-fuzzer", "campaign", id, "cell", key] as const,
  findings: (id: string, q: FindingQuery) =>
    ["redteam-fuzzer", "campaign", id, "findings", q] as const,
  finding: (id: string, caseId: string) =>
    ["redteam-fuzzer", "campaign", id, "finding", caseId] as const,
  selftest: ["redteam-fuzzer", "selftest"] as const,
}

export function useRedteamLibrary() {
  return useQuery({
    queryKey: redteamKeys.library,
    queryFn: async () => unwrap(await api.GET("/api/v1/redteam-fuzzer/library")),
    staleTime: Infinity,
  })
}

export function useRedteamCampaigns() {
  return useQuery({
    queryKey: redteamKeys.campaigns,
    queryFn: async () => unwrap(await api.GET("/api/v1/redteam-fuzzer/campaigns")),
  })
}

export function useRedteamCampaign(id: string | undefined) {
  return useQuery({
    queryKey: redteamKeys.campaign(id ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/redteam-fuzzer/campaigns/{campaign_id}", {
          params: { path: { campaign_id: id! } },
        }),
      ),
    enabled: !!id,
    staleTime: Infinity, // a saved campaign never changes
  })
}

export function useRedteamCells(id: string | undefined, q: CellQuery) {
  return useQuery({
    queryKey: redteamKeys.cells(id ?? "", q),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/redteam-fuzzer/campaigns/{campaign_id}/cells", {
          params: { path: { campaign_id: id! }, query: q },
        }),
      ),
    enabled: !!id,
    staleTime: Infinity,
  })
}

export function useRedteamCell(id: string | undefined, key: string | undefined) {
  return useQuery({
    queryKey: redteamKeys.cell(id ?? "", key ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/redteam-fuzzer/campaigns/{campaign_id}/cells/{key}", {
          params: { path: { campaign_id: id!, key: key! } },
        }),
      ),
    enabled: !!id && !!key,
    staleTime: Infinity,
  })
}

export function useRedteamFindings(id: string | undefined, q: FindingQuery) {
  return useQuery({
    queryKey: redteamKeys.findings(id ?? "", q),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/redteam-fuzzer/campaigns/{campaign_id}/findings", {
          params: { path: { campaign_id: id! }, query: q },
        }),
      ),
    enabled: !!id,
    staleTime: Infinity,
  })
}

export function useRedteamFinding(id: string | undefined, caseId: string | undefined) {
  return useQuery({
    queryKey: redteamKeys.finding(id ?? "", caseId ?? ""),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/redteam-fuzzer/campaigns/{campaign_id}/findings/{case_id}", {
          params: { path: { campaign_id: id!, case_id: caseId! } },
        }),
      ),
    enabled: !!id && !!caseId,
    staleTime: Infinity,
  })
}

/** Search every cell of the grid (offline and deterministic by seed; seconds). */
export function useStartRedteamCampaign() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: Partial<RtCampaignIn>) =>
      unwrap(await api.POST("/api/v1/redteam-fuzzer/campaigns", { body: body as RtCampaignIn })),
    onSuccess: (report) => {
      qc.setQueryData(redteamKeys.campaign(report.campaign.campaign_id), report)
      return qc.invalidateQueries({ queryKey: redteamKeys.campaigns })
    },
  })
}

/** Replay a campaign's findings against a baseline and a candidate configuration. */
export function useRedteamRegress(id: string | undefined) {
  return useMutation({
    mutationFn: async (body: RtRegressIn) =>
      unwrap(
        await api.POST("/api/v1/redteam-fuzzer/campaigns/{campaign_id}/regress", {
          params: { path: { campaign_id: id! } },
          body,
        }),
      ),
  })
}

export function useRedteamAttack() {
  return useMutation({
    mutationFn: async (body: Partial<RtAttackIn>) =>
      unwrap(await api.POST("/api/v1/redteam-fuzzer/attack", { body: body as RtAttackIn })),
  })
}

/** The last saved self-test, or `null` when none has been run yet. */
export function useRedteamSelfTest() {
  return useQuery({
    queryKey: redteamKeys.selftest,
    queryFn: async () => {
      try {
        return unwrap(await api.GET("/api/v1/redteam-fuzzer/selftest"))
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null
        throw e
      }
    },
  })
}

export function useRunRedteamSelfTest() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/v1/redteam-fuzzer/selftest/run")),
    onSuccess: (data) => qc.setQueryData(redteamKeys.selftest, data),
  })
}
