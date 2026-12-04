import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type ConnectionCard = components['schemas']['ConnectionCard']

export type ConnectionOffer = components['schemas']['ConnectionOffer']

export const connectionCardsKey = ['chat-connection-card'] as const

export const connectionCardKey = (sessionId: string, target: string) =>
  [...connectionCardsKey, sessionId, target] as const

export function chatConnectionsApi(api: ApiClient) {
  const target = (sourceId: string, sessionId: string) => ({
    params: { path: { source_id: sourceId }, query: { session: sessionId } },
  })
  return {
    list: (sessionId: string): Promise<ConnectionOffer[]> =>
      unwrap(
        api.GET('/api/v1/chat-connections', { params: { query: { session: sessionId } } }),
      ).then((page) => page.connections),
    card: (
      target: { sourceId: string } | { service: string },
      sessionId: string,
    ): Promise<ConnectionCard> =>
      unwrap(
        api.GET('/api/v1/chat-connections/card', {
          params: {
            query:
              'sourceId' in target
                ? { source_id: target.sourceId, session: sessionId }
                : { service: target.service, session: sessionId },
          },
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
    approveAccess: (requestId: string) =>
      unwrap(
        api.PATCH('/api/admin/connection-access-requests/{request_id}', {
          params: { path: { request_id: requestId } },
          body: { decision: 'approve' },
        }),
      ),
  }
}

export type ChatConnectionsClient = ReturnType<typeof chatConnectionsApi>
