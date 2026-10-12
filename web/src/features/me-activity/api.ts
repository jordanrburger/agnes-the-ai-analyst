import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type ActivitySummary = components['schemas']['ActivitySummaryResponse']
export type ActivityStrip = components['schemas']['ActivityStrip']
export type ActivityLeaderboard = components['schemas']['ActivityLeaderboard']

export function meActivityApi(api: ApiClient) {
  return {
    summary: (days: number): Promise<ActivitySummary> =>
      unwrap(api.GET('/api/me/stats/summary', { params: { query: { days: String(days) } } })),
  }
}
