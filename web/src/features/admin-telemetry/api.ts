import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type TelemetryKpis = components['schemas']['UsageKpisResponse']
export type QuietTelemetry = components['schemas']['QuietTelemetryResponse']
export type QuietMember = components['schemas']['QuietMemberRow']
export type AppUsageRow = components['schemas']['AdminAppRow']

export const TELEMETRY_WINDOWS = ['1440', '10080', '43200', '129600', '525600'] as const
export type TelemetryWindow = (typeof TELEMETRY_WINDOWS)[number]

export const GROUP_BYS = ['day', 'username', 'tool_name', 'source', 'ref_id', 'raw'] as const
export type GroupBy = (typeof GROUP_BYS)[number]

export const LLM_WINDOWS = ['1d', '7d', '30d', 'all'] as const
export type LlmWindow = (typeof LLM_WINDOWS)[number]

export const PAGE_SIZE = 100
export const MAX_OFFSET = 50_000

export interface UsageEventRow {
  id?: string | number | null
  occurred_at?: string | null
  username?: string | null
  source?: string | null
  event_type?: string | null
  tool_name?: string | null
  skill_name?: string | null
  subagent_type?: string | null
  command_name?: string | null
  is_error?: boolean | null
}

export interface UsageGroupRow {
  bucket?: string | number | null
  invocations?: number | null
  distinct_users?: number | null
  distinct_sessions?: number | null
  errors?: number | null
}

export interface UsageQuery {
  rows: (UsageEventRow & UsageGroupRow)[]
  total: number
  offset: number
  nextOffset: number | null
}

export interface QueryTableRow {
  table_id?: string | null
  registered?: boolean | null
  queries?: number | null
  failed?: number | null
  remote?: number | null
  local?: number | null
  scan_bytes?: number | null
}

export interface QueryTelemetry {
  total_scan_bytes?: number | null
  remote_queries?: number | null
  local_queries?: number | null
  snapshot_creates?: number | null
  top_tables?: QueryTableRow[]
}

export interface LlmGroup {
  key?: string | null
  calls?: number | null
  failed_calls?: number | null
  incomplete_calls?: number | null
  error_types?: string[] | null
  input_tokens?: number | null
  output_tokens?: number | null
  cache_read_tokens?: number | null
  cache_creation_tokens?: number | null
  cached_input_share?: number | null
  cost_usd?: number | null
  priced_models?: string[] | null
}

export interface LlmCost {
  totals: {
    cost_usd?: number | null
    calls?: number | null
    failed_calls?: number | null
    incomplete_calls?: number | null
  }
  groups: LlmGroup[]
}

export const FILTER_KEYS = ['username', 'tool_name', 'source', 'event_type'] as const
export type FilterKey = (typeof FILTER_KEYS)[number]

export interface TelemetryFilters {
  window: TelemetryWindow
  q: string
  username?: string
  tool_name?: string
  source?: string
  event_type?: string
  only_errors?: boolean
}

export type TelemetryFacets = Record<FilterKey, Record<string, number>>

function baseQuery({ window, q, only_errors, ...facets }: TelemetryFilters) {
  return {
    since_minutes: Number(window),
    q: q || undefined,
    username: facets.username || undefined,
    tool_name: facets.tool_name || undefined,
    source: facets.source || undefined,
    event_type: facets.event_type || undefined,
    only_errors: only_errors || undefined,
  }
}

function countsOf(list: { value?: unknown; count: number }[]): Record<string, number> {
  return Object.fromEntries(
    list
      .filter((item) => item.value !== null && item.value !== undefined && item.value !== '')
      .map((item) => [String(item.value), item.count]),
  )
}

export type SummaryWindow = '7d' | '30d' | 'all'

export function summaryWindow(window: TelemetryWindow): SummaryWindow {
  const minutes = Number(window)
  if (minutes <= 10080) return '7d'
  if (minutes <= 43200) return '30d'
  return 'all'
}

export function appUsageDays(window: TelemetryWindow): number {
  return Math.ceil(Number(window) / 1440)
}

export function telemetryApi(api: ApiClient) {
  return {
    appUsage: async (window: TelemetryWindow): Promise<AppUsageRow[]> => {
      const response = await unwrap(
        api.GET('/api/admin/data-apps/usage', {
          params: { query: { days: appUsageDays(window) } },
        }),
      )
      return response.apps
    },
    facets: async (window: TelemetryWindow): Promise<TelemetryFacets> => {
      const response = await unwrap(
        api.GET('/api/admin/telemetry/facets', {
          params: { query: { since_minutes: Number(window) } },
        }),
      )
      return {
        username: countsOf(response.users),
        tool_name: countsOf(response.tools),
        source: countsOf(response.sources),
        event_type: countsOf(response.event_types),
      }
    },
    kpis: (filters: TelemetryFilters): Promise<TelemetryKpis> =>
      unwrap(api.GET('/api/admin/telemetry/kpis', { params: { query: baseQuery(filters) } })),
    events: async (
      filters: TelemetryFilters,
      groupBy: GroupBy,
      offset: number,
    ): Promise<UsageQuery> => {
      const response = await unwrap(
        api.GET('/api/admin/telemetry/query', {
          params: {
            query: {
              ...baseQuery(filters),
              group_by: groupBy === 'raw' ? undefined : groupBy,
              sort: groupBy === 'raw' ? 'occurred_at:desc' : 'invocations:desc',
              limit: PAGE_SIZE,
              offset,
            },
          },
        }),
      )
      return {
        rows: response.rows as UsageQuery['rows'],
        total: response.total,
        offset: response.offset,
        nextOffset: response.next_offset ?? null,
      }
    },
    queryTelemetry: async (window: TelemetryWindow): Promise<QueryTelemetry> => {
      const response = await unwrap(
        api.GET('/api/admin/telemetry/summary', {
          params: { query: { window: summaryWindow(window) } },
        }),
      )
      return response.query_telemetry as QueryTelemetry
    },
    quiet: (): Promise<QuietTelemetry> => unwrap(api.GET('/api/admin/telemetry/quiet')),
    llmCost: async (window: LlmWindow): Promise<LlmCost> => {
      const response = await unwrap(
        api.GET('/api/admin/telemetry/llm-cost', { params: { query: { window, by: 'workload' } } }),
      )
      return { totals: response.totals, groups: response.groups as LlmGroup[] }
    },
  }
}
