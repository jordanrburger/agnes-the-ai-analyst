import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'

export type BindOutcome = 'ok' | 'invalid' | 'throttled' | 'error'

export function slackBindApi(api: ApiClient) {
  return {
    bind: async (code: string): Promise<BindOutcome> => {
      try {
        await unwrap(api.POST('/api/slack/bind', { body: { code } }))
        return 'ok'
      } catch (error) {
        if (error instanceof ApiError && error.status === 400) return 'invalid'
        if (error instanceof ApiError && error.status === 429) return 'throttled'
        return 'error'
      }
    },
  }
}
