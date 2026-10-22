import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import type { CreatedSession, HistoryMessage } from './model'
import type { OpenSocket, Ticket } from './stream'

export type SessionRow = components['schemas']['ChatSessionRow']

export const chatApi = (api: ApiClient) => {
  const path = (chatId: string) => ({ params: { path: { chat_id: chatId } } })
  return {
    messages: async (chatId: string): Promise<HistoryMessage[]> => {
      const body = await unwrap(api.GET('/api/chat/sessions/{chat_id}/messages', path(chatId)))
      return Array.isArray(body) ? body : body.messages
    },
    sessions: async (): Promise<SessionRow[]> => {
      const body = await unwrap(api.GET('/api/chat/sessions'))
      return Array.isArray(body) ? body : body.sessions
    },
    create: (): Promise<CreatedSession> =>
      unwrap(api.POST('/api/chat/sessions', { body: { surface: 'web', memory_off: false } })),
    ticket: async (chatId: string): Promise<Ticket> => {
      const t = await unwrap(api.POST('/api/chat/sessions/{chat_id}/ticket', path(chatId)))
      return { wsUrl: t.ws_url, turnInFlight: t.turn_in_flight }
    },
    cancel: async (chatId: string, turnIds: string[]): Promise<void> => {
      await unwrap(
        api.POST('/api/chat/sessions/{chat_id}/turns/cancel', {
          ...path(chatId),
          body: { turn_ids: turnIds },
        }),
      )
    },
  }
}

export type ChatApi = ReturnType<typeof chatApi>

export const browserSocket: OpenSocket = (path, handlers) => {
  const proto = window.location.protocol === 'https:' ? 'wss' : 'ws'
  const ws = new WebSocket(`${proto}://${window.location.host}${path}`)
  ws.addEventListener('open', () => handlers.onOpen())
  ws.addEventListener('message', (event) => {
    if (typeof event.data === 'string') handlers.onMessage(event.data)
  })
  ws.addEventListener('close', (event) => handlers.onClose(event.code, event.reason))
  return {
    isOpen: () => ws.readyState === WebSocket.OPEN,
    send: (data) => ws.send(data),
    close: () => ws.close(),
  }
}
