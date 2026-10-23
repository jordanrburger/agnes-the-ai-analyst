import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { StackCandidate } from './addCommand'

const TYPES = ['data_package', 'memory_domain'] as const

export const stackApi = (api: ApiClient) => ({
  browse: async (): Promise<StackCandidate[]> => {
    const lists = await Promise.all(
      TYPES.map(async (type) => {
        try {
          const body = await unwrap(api.GET('/api/stack/browse', { params: { query: { type } } }))
          return body.items.map((item) => ({ ...item, resource_type: type }))
        } catch {
          return []
        }
      }),
    )
    return lists.flat()
  },
  subscribe: (resourceType: string, resourceId: string): Promise<unknown> =>
    unwrap(
      api.POST('/api/stack/subscribe', {
        body: { resource_type: resourceType, resource_id: resourceId },
      }),
    ),
  markStackSetup: async (): Promise<void> => {
    try {
      const { error } = await api.PUT('/api/chat/journey', { body: { stack_setup_done: true } })
      if (error !== undefined) return
    } catch {
      return
    }
  },
})

export type StackApi = ReturnType<typeof stackApi>
