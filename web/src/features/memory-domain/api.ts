import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { MemoryDomain } from './types'

export const memoryDomainApi = (api: ApiClient) => ({
  get: (slug: string, source: string): Promise<MemoryDomain> =>
    unwrap(
      api.GET('/api/memory/domains/{slug}', { params: { path: { slug }, query: { source } } }),
    ),
  keepLocal: (domainId: string): Promise<unknown> =>
    unwrap(
      api.POST('/api/stack/subscribe', {
        body: { resource_type: 'memory_domain', resource_id: domainId },
      }),
    ),
  removeLocal: (domainId: string): Promise<void> =>
    unwrap(
      api.DELETE('/api/stack/subscription/{resource_type}/{resource_id}', {
        params: { path: { resource_type: 'memory_domain', resource_id: domainId } },
      }),
    ),
})
