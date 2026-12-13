import createClient from "openapi-fetch"

import type { components, paths } from "./generated/schema"

/**
 * Typed API client. Requests go to same-origin `/api/v1/*`, which
 * next.config.ts rewrites to the FastAPI service (EVALS_API_URL), so the
 * browser never needs CORS or knowledge of the backend host.
 */
export const api = createClient<paths>({ baseUrl: "" })

export type Schemas = components["schemas"]
export type ProjectInfo = Schemas["ProjectInfo"]
export type EvalRun = Schemas["EvalRun"]
export type Health = Schemas["Health"]
export type CaseResult = Schemas["CaseResultOut"]
export type Estimate = Schemas["Estimate"]

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status?: number,
  ) {
    super(message)
    this.name = "ApiError"
  }
}

/** Unwrap an openapi-fetch result, throwing a typed error on failure. */
export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.data === undefined) {
    const detail =
      typeof result.error === "object" && result.error && "detail" in result.error
        ? String((result.error as { detail: unknown }).detail)
        : result.response.statusText
    throw new ApiError(detail || "request failed", result.response.status)
  }
  return result.data
}

// Project 01 — Golden Dataset
export type DatasetSummary = Schemas["DatasetSummary"]
export type DatasetManifest = Schemas["DatasetManifest"]
export type AuditReport = Schemas["AuditReport"]
export type CasePage = Schemas["CasePage"]
export type CaseOut = Schemas["CaseOut"]
export type BaselineSummary = Schemas["BaselineSummary"]
export type Baseline = Schemas["Baseline"]
export type BaselineDiff = Schemas["BaselineDiff"]
