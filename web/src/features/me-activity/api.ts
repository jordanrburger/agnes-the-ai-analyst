import { infiniteQueryOptions, keepPreviousData, queryOptions } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type ActivitySummary = components['schemas']['ActivitySummaryResponse']
export type ActivityStrip = components['schemas']['ActivityStrip']
export type ActivityLeaderboard = components['schemas']['ActivityLeaderboard']
export type ActivitySkills = components['schemas']['ActivitySkills']
export type SelfTokens = components['schemas']['SelfTokensResponse']
export type SelfSessions = components['schemas']['SelfSessionsResponse']
export type SelfSessionRow = components['schemas']['SelfSessionRow']
export type SelfAudit = components['schemas']['SelfAuditResponse']
export type SelfSync = components['schemas']['SelfSyncResponse']
export type AuditEventRow = components['schemas']['AuditEventRow']
export type AuditCursor = components['schemas']['AuditCursor']
export type Rating = components['schemas']['RatingOut']
export type RatingsPage = components['schemas']['RatingsPage']
export type ClaudeEnterpriseActivity = components['schemas']['ClaudeEnterpriseActivityResponse']

export const SESSIONS_PAGE = 25
const EVENTS_PAGE = 50
export const PERIOD_CHOICES = [7, 30, 90] as const
const STALE_MS = 60_000
const FAILS_FAST = { retry: 1, meta: { recoverWhenServerIsBack: false } } as const

function cursorQuery(cursor: AuditCursor | null) {
  return cursor ? { cursor_ts: cursor.timestamp, cursor_id: cursor.id } : {}
}

export function meActivityApi(api: ApiClient) {
  return {
    summary: (days: number, signal?: AbortSignal): Promise<ActivitySummary> =>
      unwrap(
        api.GET('/api/me/stats/summary', { signal, params: { query: { days: String(days) } } }),
      ),
    claudeEnterprise: (days: number, signal?: AbortSignal): Promise<ClaudeEnterpriseActivity> =>
      unwrap(
        api.GET('/api/me/stats/claude-enterprise', {
          signal,
          params: { query: { days: String(days) } },
        }),
      ),
    tokens: (days: number, signal?: AbortSignal): Promise<SelfTokens> =>
      unwrap(api.GET('/api/me/stats/tokens', { signal, params: { query: { days } } })),
    sessions: (days: number, offset: number, signal?: AbortSignal): Promise<SelfSessions> =>
      unwrap(
        api.GET('/api/me/stats/sessions', {
          signal,
          params: { query: { days, offset, limit: SESSIONS_PAGE } },
        }),
      ),
    restrictSession: (sessionId: string, restricted: boolean) =>
      unwrap(
        api.PUT('/api/upload/restricted-sessions/{session_id}', {
          params: { path: { session_id: sessionId } },
          body: { restricted, source: 'analyst' },
        }),
      ),
    ratings: (offset: number, limit: number, q?: string): Promise<RatingsPage> =>
      unwrap(
        api.GET('/api/me/sessions/ratings', {
          params: { query: { offset, limit, ...(q ? { q } : {}) } },
        }),
      ),
    reportRating: (source: Rating['source'], threadId: string, reason: string) =>
      unwrap(
        api.POST('/api/me/sessions/ratings/{source}/{thread_id}/report', {
          params: { path: { source: source as 'analyst' | 'chat', thread_id: threadId } },
          body: { reason },
        }),
      ),
    queries: (days: number, cursor: AuditCursor | null, signal?: AbortSignal): Promise<SelfAudit> =>
      unwrap(
        api.GET('/api/me/stats/queries', {
          signal,
          params: { query: { days, limit: EVENTS_PAGE, ...cursorQuery(cursor) } },
        }),
      ),
    sync: (days: number, cursor: AuditCursor | null, signal?: AbortSignal): Promise<SelfSync> =>
      unwrap(
        api.GET('/api/me/stats/sync', {
          signal,
          params: { query: { days, limit: EVENTS_PAGE, ...cursorQuery(cursor) } },
        }),
      ),
  }
}

export const summaryQuery = (api: ApiClient, days: number) =>
  queryOptions({
    queryKey: ['me-activity', 'summary', days],
    queryFn: ({ signal }) => meActivityApi(api).summary(days, signal),
    placeholderData: keepPreviousData,
    staleTime: STALE_MS,
    ...FAILS_FAST,
    refetchOnWindowFocus: false,
  })

export const tokensQuery = (api: ApiClient, days: number) =>
  queryOptions({
    queryKey: ['me-activity', 'tokens', days],
    queryFn: ({ signal }) => meActivityApi(api).tokens(days, signal),
    placeholderData: keepPreviousData,
    staleTime: STALE_MS,
    ...FAILS_FAST,
  })

export const sessionsQuery = (api: ApiClient, days: number, offset: number) =>
  queryOptions({
    queryKey: ['me-activity', 'sessions', days, offset],
    queryFn: ({ signal }) => meActivityApi(api).sessions(days, offset, signal),
    placeholderData: keepPreviousData,
    staleTime: STALE_MS,
    ...FAILS_FAST,
  })

const eventPagesQuery = <T extends { next_cursor?: AuditCursor | null }>(
  key: 'queries' | 'sync',
  days: number,
  fetchPage: (cursor: AuditCursor | null, signal: AbortSignal) => Promise<T>,
) =>
  infiniteQueryOptions({
    queryKey: ['me-activity', key, days],
    queryFn: ({ pageParam, signal }) => fetchPage(pageParam, signal),
    initialPageParam: null as AuditCursor | null,
    getNextPageParam: (page: T) => page.next_cursor ?? undefined,
    placeholderData: keepPreviousData,
    staleTime: STALE_MS,
    ...FAILS_FAST,
  })

export const queriesPagesQuery = (api: ApiClient, days: number) =>
  eventPagesQuery('queries', days, (cursor, signal) =>
    meActivityApi(api).queries(days, cursor, signal),
  )

export const syncPagesQuery = (api: ApiClient, days: number) =>
  eventPagesQuery('sync', days, (cursor, signal) => meActivityApi(api).sync(days, cursor, signal))
