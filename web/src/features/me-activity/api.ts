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

function cursorQuery(cursor: AuditCursor | null) {
  return cursor ? { cursor_ts: cursor.timestamp, cursor_id: cursor.id } : {}
}

export function meActivityApi(api: ApiClient) {
  return {
    summary: (days: number): Promise<ActivitySummary> =>
      unwrap(api.GET('/api/me/stats/summary', { params: { query: { days: String(days) } } })),
    claudeEnterprise: (days: number): Promise<ClaudeEnterpriseActivity> =>
      unwrap(
        api.GET('/api/me/stats/claude-enterprise', { params: { query: { days: String(days) } } }),
      ),
    tokens: (days: number): Promise<SelfTokens> =>
      unwrap(api.GET('/api/me/stats/tokens', { params: { query: { days } } })),
    sessions: (days: number, offset: number): Promise<SelfSessions> =>
      unwrap(
        api.GET('/api/me/stats/sessions', {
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
    queries: (days: number, cursor: AuditCursor | null): Promise<SelfAudit> =>
      unwrap(
        api.GET('/api/me/stats/queries', {
          params: { query: { days, limit: EVENTS_PAGE, ...cursorQuery(cursor) } },
        }),
      ),
    sync: (days: number, cursor: AuditCursor | null): Promise<SelfSync> =>
      unwrap(
        api.GET('/api/me/stats/sync', {
          params: { query: { days, limit: EVENTS_PAGE, ...cursorQuery(cursor) } },
        }),
      ),
  }
}
