import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type ConnectionCard = components['schemas']['ConnectionCard']

export const connectionCardKey = (sessionId: string, sourceId: string) =>
  ['chat-connection-card', sessionId, sourceId] as const

export function chatConnectionsApi(api: ApiClient) {
  const target = (sourceId: string, sessionId: string) => ({
    params: { path: { source_id: sourceId }, query: { session: sessionId } },
  })
  return {
    card: (sourceId: string, sessionId: string): Promise<ConnectionCard> =>
      unwrap(
        api.GET('/api/v1/chat-connections/card', {
          params: { query: { source_id: sourceId, session: sessionId } },
        }),
      ),
    attach: (sourceId: string, sessionId: string): Promise<ConnectionCard> =>
      unwrap(api.PUT('/api/v1/chat-connections/{source_id}/agent', target(sourceId, sessionId))),
    detach: async (sourceId: string, sessionId: string): Promise<null> => {
      await unwrap(
        api.DELETE('/api/v1/chat-connections/{source_id}/agent', target(sourceId, sessionId)),
      )
      return null
    },
    requestAccess: (sourceId: string, sessionId: string) =>
      unwrap(
        api.POST('/api/v1/connection-access-requests', {
          body: { source_id: sourceId, session_id: sessionId },
        }),
      ),
  }
}

export type ChatConnectionsClient = ReturnType<typeof chatConnectionsApi>
