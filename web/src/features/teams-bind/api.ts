import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'

export type TeamsLink =
  | { state: 'ready'; code: string; displayName: string | null }
  | { state: 'invalid' }
  | { state: 'missing' }
  | { state: 'off' }

export function teamsBindApi(api: ApiClient) {
  return {
    preview: async (code: string | null): Promise<TeamsLink> => {
      if (!code) return { state: 'missing' }
      try {
        const r = await unwrap(api.GET('/api/teams/bind', { params: { query: { code } } }))
        return { state: 'ready', code, displayName: r.display_name ?? null }
      } catch (error) {
        if (error instanceof ApiError && error.status === 400) return { state: 'invalid' }
        if (error instanceof ApiError && error.status === 404) return { state: 'off' }
        throw error
      }
    },
    bind: async (code: string): Promise<'ok' | 'invalid'> => {
      try {
        await unwrap(api.POST('/api/teams/bind', { body: { code } }))
        return 'ok'
      } catch (error) {
        if (error instanceof ApiError && error.status === 400) return 'invalid'
        throw error
      }
    },
  }
}
