import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { DataSourcesOverview, SourceConnection } from './types'

export function adminDataSourcesApi(api: ApiClient) {
  return {
    overview: (): Promise<DataSourcesOverview> =>
      unwrap(api.GET('/api/admin/data-sources/overview')),
    connection: (id: string): Promise<SourceConnection> =>
      unwrap(
        api.GET('/api/admin/source-connections/{connection_id}', {
          params: { path: { connection_id: id } },
        }),
      ),
  }
}
