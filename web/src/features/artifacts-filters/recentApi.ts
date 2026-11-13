import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'

export type RecentArtifact = components['schemas']['RecentArtifact']
export type RecentArtifactsPage = components['schemas']['RecentArtifactsResponse']
export type RecentSettings = components['schemas']['RecentArtifactsSettings']

export const RECENT_PAGE = 50

export const RECENT_KEYS = {
  list: ['artifacts-filters', 'recent', 'list'] as const,
  settings: ['artifacts-filters', 'recent', 'settings'] as const,
}

export function recentArtifactsApi(api: ApiClient) {
  return {
    list: (cursor?: string): Promise<RecentArtifactsPage> =>
      unwrap(
        api.GET('/api/me/recent-artifacts', {
          params: { query: { limit: RECENT_PAGE, ...(cursor ? { cursor } : {}) } },
        }),
      ),
    settings: (): Promise<RecentSettings> => unwrap(api.GET('/api/me/recent-artifacts/settings')),
    setRetention: (days: number | null): Promise<RecentSettings> =>
      unwrap(api.PUT('/api/me/recent-artifacts/settings', { body: { retention_days: days } })),
    remove: async (artifactId: string): Promise<void> => {
      await unwrap(
        api.POST('/api/me/recent-artifacts/remove', { body: { artifact_id: artifactId } }),
      )
    },
    clearHistory: async (): Promise<void> => {
      await unwrap(api.DELETE('/api/me/recent-artifacts'))
    },
  }
}

export type RecentApi = ReturnType<typeof recentArtifactsApi>
