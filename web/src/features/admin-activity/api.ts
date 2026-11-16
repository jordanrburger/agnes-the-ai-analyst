import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type ActivityKpis = components['schemas']['ObservabilityKpisResponse']
export type ActivityFacetsResponse = components['schemas']['ObservabilityFacetsResponse']
export type ActivityHealth = components['schemas']['ActivityHealthResponse']
export type ActivityCursor = components['schemas']['ActivityNextCursor']

export const ACTIVITY_WINDOWS = ['60', '360', '1440', '10080', '43200'] as const
export type ActivityWindow = (typeof ACTIVITY_WINDOWS)[number]

export const FILTER_KEYS = [
  'user_id',
  'action_prefix',
  'result_class',
  'source',
  'resource_prefix',
] as const
export type FilterKey = (typeof FILTER_KEYS)[number]

export const PAGE_SIZE = 100

export interface ActivityFilters extends Partial<Record<FilterKey, string>> {
  window: ActivityWindow
  q: string
  self_reads: boolean
}

export interface ActivityRow {
  id: string | number
  timestamp?: string | null
  user_id?: string | null
  user_email?: string | null
  user_name?: string | null
  action?: string | null
  resource?: string | null
  params?: unknown
  result?: string | null
  result_payload?: unknown
  duration_ms?: number | null
  params_before?: unknown
  client_ip?: string | null
  client_kind?: string | null
  correlation_id?: string | null
  trail?: string | null
  source?: string | null
  group_labels?: Record<string, string>
}

export interface ActivityPage {
  rows: ActivityRow[]
  next_cursor?: ActivityCursor | null
}

export interface ActivityFacets {
  counts: Partial<Record<FilterKey, Record<string, number>>>
  users: Record<string, string>
}

function countsOf(list: { value?: string | null; count: number }[] | undefined) {
  const counts: Record<string, number> = {}
  for (const item of list ?? []) if (item.value) counts[item.value] = item.count
  return counts
}

function baseQuery(filters: ActivityFilters) {
  return {
    since_minutes: Number(filters.window),
    q: filters.q || undefined,
    include_self_reads: filters.self_reads || undefined,
    ...Object.fromEntries(FILTER_KEYS.map((key) => [key, filters[key] || undefined])),
  }
}

export function activityApi(api: ApiClient) {
  return {
    timeline: async (filters: ActivityFilters, cursor: ActivityCursor | null) => {
      const page = await unwrap(
        api.GET('/api/admin/activity', {
          params: {
            query: {
              ...baseQuery(filters),
              limit: PAGE_SIZE,
              ...(cursor
                ? { cursor_ts: cursor.ts, cursor_id: cursor.id, since_ts: cursor.since_ts }
                : {}),
            },
          },
        }),
      )
      return { rows: page.rows as unknown as ActivityRow[], next_cursor: page.next_cursor }
    },
    facets: async (filters: ActivityFilters): Promise<ActivityFacets> => {
      const data = await unwrap(
        api.GET('/api/admin/observability/facets', { params: { query: baseQuery(filters) } }),
      )
      return {
        counts: {
          user_id: Object.fromEntries(data.users.map((user) => [user.id, user.count])),
          action_prefix: countsOf(data.actions),
          result_class: countsOf(data.result_classes),
          source: countsOf(data.sources),
          resource_prefix: countsOf(data.resource_prefixes),
        },
        users: Object.fromEntries(data.users.map((user) => [user.id, user.label])),
      }
    },
    kpis: (filters: ActivityFilters) =>
      unwrap(api.GET('/api/admin/observability/kpis', { params: { query: baseQuery(filters) } })),
    health: () => unwrap(api.GET('/api/admin/activity/health')),
  }
}
