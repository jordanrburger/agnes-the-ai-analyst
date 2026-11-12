import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { SubmissionsFilters, StoreSubmissionsListResponse } from './types'

export function storeSubmissionsApi(api: ApiClient) {
  return {
    list: (filters: SubmissionsFilters): Promise<StoreSubmissionsListResponse> =>
      unwrap(
        api.GET('/api/admin/store/submissions', {
          params: {
            query: {
              status: filters.status || undefined,
              submitter: filters.submitter || undefined,
              type: filters.type || undefined,
              q: filters.q || undefined,
              name: filters.name || undefined,
              version: filters.version || undefined,
              sort: filters.sort || undefined,
              order: filters.order || undefined,
              limit: filters.limit,
              skip: filters.skip,
            },
          },
        }),
      ),
  }
}
