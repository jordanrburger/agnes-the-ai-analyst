import { ApiError } from '../../api/errors'
import type { PageHeaderStatus } from '../../patterns/PageHeader'
import type { Draft } from './api'

export const GRAPH_OFF_MESSAGE =
  'The ontology builder is part of the fact-graph feature, which is off on this instance (graph.enabled). Ask an admin to enable it in instance.yaml or via AGNES_GRAPH_ENABLED=1.'

export function errorDetail(error: unknown, fallback: string): string {
  if (error instanceof ApiError) {
    const detail = error.detail as { message?: unknown; error?: unknown } | null | undefined
    if (detail && typeof detail === 'object') {
      if (typeof detail.message === 'string') return detail.message
      if (typeof detail.error === 'string') return detail.error
    }
    return error.message || fallback
  }
  return error instanceof Error ? error.message : fallback
}

export function draftStatus(draft: Draft): PageHeaderStatus {
  return draft.saved_model_slug
    ? { label: `Published as "${draft.saved_model_slug}"`, tone: 'ready' }
    : { label: 'Draft — changes not published', tone: 'draft' }
}

export function failureMessage(error: unknown): {
  blocked: boolean
  database: boolean
  message: string
} {
  if (error instanceof ApiError && error.status === 404) {
    return { blocked: true, database: false, message: GRAPH_OFF_MESSAGE }
  }
  if (error instanceof ApiError && error.status === 501) {
    return {
      blocked: true,
      database: true,
      message:
        'The ontology builder needs the Postgres app-state backend to save a working draft (this instance is still on DuckDB). See Database to migrate.',
    }
  }
  return {
    blocked: false,
    database: false,
    message: errorDetail(error, 'Failed to load the ontology builder'),
  }
}
