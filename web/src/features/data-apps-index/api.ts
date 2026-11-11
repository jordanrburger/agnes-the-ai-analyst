import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { DataAppRow } from './types'

export interface DataAppsPage {
  enabled: boolean
  apps: DataAppRow[]
}

export function dataAppsApi(api: ApiClient) {
  return {
    list: async (): Promise<DataAppsPage> => {
      try {
        const apps = await unwrap(api.GET('/api/data-apps', {}))
        return { enabled: true, apps }
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return { enabled: false, apps: [] }
        throw e
      }
    },
    setLabels: (slug: string, body: { add?: string[]; remove?: string[] }) =>
      unwrap(api.PUT('/api/data-apps/{slug}/labels', { params: { path: { slug } }, body })),
  }
}
