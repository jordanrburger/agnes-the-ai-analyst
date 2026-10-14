import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type {
  BreakdownBody,
  CompletenessBody,
  FleetBody,
  FleetRow,
  FleetTotals,
  ProviderCondition,
  Scope,
} from './types'

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' ? (value as Record<string, unknown>) : {}
}

export interface ActionResult {
  queuedCount: number | null
}

function queued(body: unknown): ActionResult {
  const count = asRecord(body).queued_count
  return { queuedCount: typeof count === 'number' ? count : null }
}

export function extractionApi(api: ApiClient) {
  return {
    fleet: async (scope: Scope): Promise<FleetBody> => {
      const body = await unwrap(
        api.GET('/api/admin/sharepoint/extraction/runs', {
          params: { query: scope === 'all' ? { all: true } : { active: true } },
        }),
      )
      const usage = asRecord(body.llm_usage_totals).estimated_cost_usd
      return {
        connections: body.connections as unknown as FleetRow[],
        totals: body.totals as FleetTotals,
        conditions: Array.isArray(body.conditions) ? (body.conditions as ProviderCondition[]) : [],
        jobs: asRecord(body.jobs) as FleetBody['jobs'],
        llmUsageCostUsd: typeof usage === 'number' ? usage : null,
      }
    },
    breakdown: async (
      connectionId: string,
      since: string,
      until: string,
    ): Promise<BreakdownBody> => {
      const body = await unwrap(
        api.GET('/api/admin/sharepoint/connections/{connection_id}/extraction/breakdown', {
          params: {
            path: { connection_id: connectionId },
            query: { since: since || undefined, until: until || undefined },
          },
        }),
      )
      return body as unknown as BreakdownBody
    },
    completeness: async (connectionId: string, refresh: boolean): Promise<CompletenessBody> => {
      const body = await unwrap(
        api.GET('/api/admin/sharepoint/connections/{connection_id}/extraction/completeness', {
          params: { path: { connection_id: connectionId }, query: refresh ? { refresh } : {} },
        }),
      )
      return body as CompletenessBody
    },
    retryFailed: async (connectionId: string): Promise<ActionResult> =>
      queued(
        await unwrap(
          api.POST('/api/admin/sharepoint/connections/{connection_id}/extract', {
            params: { path: { connection_id: connectionId } },
            body: { retry_failed: true },
          }),
        ),
      ),
    retryEmpty: async (connectionId: string): Promise<ActionResult> =>
      queued(
        await unwrap(
          api.POST('/api/admin/sharepoint/connections/{connection_id}/extraction/retry-empty', {
            params: { path: { connection_id: connectionId } },
          }),
        ),
      ),
    rerun: async (connectionId: string): Promise<ActionResult> =>
      queued(
        await unwrap(
          api.POST('/api/admin/sharepoint/connections/{connection_id}/extract', {
            params: { path: { connection_id: connectionId } },
          }),
        ),
      ),
    cancel: async (runId: string): Promise<void> => {
      await unwrap(
        api.POST('/api/admin/sharepoint/extraction/runs/{run_id}/cancel', {
          params: { path: { run_id: runId } },
        }),
      )
    },
  }
}
