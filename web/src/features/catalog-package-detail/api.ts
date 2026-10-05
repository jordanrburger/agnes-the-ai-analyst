import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { DataPackageDetail } from './types'

export function packageDetailApi(api: ApiClient) {
  return {
    get: (slug: string, source?: string): Promise<DataPackageDetail> =>
      unwrap(
        api.GET('/api/data-packages/{slug}/detail', {
          params: { path: { slug }, query: { source } },
        }),
      ),
    subscribe: (resourceId: string): Promise<unknown> =>
      unwrap(
        api.POST('/api/stack/subscribe', {
          body: { resource_type: 'data_package', resource_id: resourceId },
        }),
      ),
    unsubscribe: (resourceId: string): Promise<void> =>
      unwrap(
        api.DELETE('/api/stack/subscription/{resource_type}/{resource_id}', {
          params: { path: { resource_type: 'data_package', resource_id: resourceId } },
        }),
      ),
  }
}
