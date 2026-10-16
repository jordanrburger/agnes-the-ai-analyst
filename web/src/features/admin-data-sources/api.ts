import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { DataSourcesOverview } from './types'

export function adminDataSourcesApi(api: ApiClient) {
  return {
    overview: (): Promise<DataSourcesOverview> =>
      unwrap(api.GET('/api/admin/data-sources/overview')),
  }
}
