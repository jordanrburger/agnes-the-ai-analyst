import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type AppUsageRow = components['schemas']['AdminAppRow']

export const APP_USAGE_WINDOWS = ['1', '7', '30', '90', '365'] as const
export type AppUsageWindow = (typeof APP_USAGE_WINDOWS)[number]
export const DEFAULT_APP_USAGE_WINDOW: AppUsageWindow = '7'

export function appUsageApi(api: ApiClient) {
  return {
    usage: async (window: AppUsageWindow): Promise<AppUsageRow[]> => {
      const response = await unwrap(
        api.GET('/api/admin/data-apps/usage', { params: { query: { days: Number(window) } } }),
      )
      return response.apps
    },
  }
}
