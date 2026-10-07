import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { ChatSession, TailTicket } from './types'

export function adminChatApi(api: ApiClient) {
  return {
    list: async (): Promise<ChatSession[]> => {
      const body = await unwrap(api.GET('/admin/chat'))
      if (typeof body === 'string') throw new Error('Expected the JSON session list, got HTML')
      return body.sessions
    },
    kill: (chat_id: string) =>
      unwrap(api.DELETE('/admin/chat/{chat_id}', { params: { path: { chat_id } } })),
    tailTicket: (chat_id: string): Promise<TailTicket> =>
      unwrap(api.POST('/admin/chat/{chat_id}/tail-ticket', { params: { path: { chat_id } } })),
  }
}

export type AdminChatClient = ReturnType<typeof adminChatApi>
