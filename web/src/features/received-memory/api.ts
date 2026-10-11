import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type ReceivedItem = components['schemas']['ReceivedItemOut']

export function receivedMemoryApi(api: ApiClient) {
  const path = (itemId: string) => ({ params: { path: { item_id: itemId } } })
  return {
    list: async (): Promise<ReceivedItem[]> => {
      const response = await unwrap(
        api.GET('/api/memory/received', { params: { query: { include_dismissed: true } } }),
      )
      return response.items
    },
    dismiss: (itemId: string): Promise<ReceivedItem> =>
      unwrap(api.PUT('/api/memory/received/{item_id}/dismissal', path(itemId))),
    restore: (itemId: string): Promise<unknown> =>
      unwrap(api.DELETE('/api/memory/received/{item_id}/dismissal', path(itemId))),
    report: (itemId: string, note: string): Promise<unknown> =>
      unwrap(
        api.POST('/api/memory/received/{item_id}/reports', { ...path(itemId), body: { note } }),
      ),
  }
}

export type ReceivedMemoryApi = ReturnType<typeof receivedMemoryApi>
