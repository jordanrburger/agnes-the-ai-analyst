import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { DataAppRow } from './types'

export interface DataAppsPage {
  enabled: boolean
  apps: DataAppRow[]
}

export function dataAppsApi(api: ApiClient) {
  return {
    list: async (trashed = false): Promise<DataAppsPage> => {
      try {
        const apps = await unwrap(
          api.GET('/api/data-apps', trashed ? { params: { query: { trashed: true } } } : {}),
        )
        return { enabled: true, apps }
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return { enabled: false, apps: [] }
        throw e
      }
    },
    listServiceApps: async (): Promise<DataAppRow[]> => {
      try {
        return await unwrap(api.GET('/api/data-apps', { params: { query: { view: 'service' } } }))
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return []
        throw e
      }
    },
    setLabels: (slug: string, body: { add?: string[]; remove?: string[] }) =>
      unwrap(api.PUT('/api/data-apps/{slug}/labels', { params: { path: { slug } }, body })),
  }
}
