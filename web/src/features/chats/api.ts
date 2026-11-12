import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { ChatsList } from './types'

export function chatsApi(api: ApiClient) {
  const path = (id: string) => ({ params: { path: { chat_id: id } } })
  return {
    overview: (): Promise<ChatsList> => unwrap(api.GET('/api/chat/overview')),
    setPinned: (id: string, pinned: boolean) =>
      unwrap(api.PUT('/api/chat/sessions/{chat_id}/pin', { ...path(id), body: { pinned } })),
    setArchived: (id: string, archived: boolean) =>
      unwrap(api.PUT('/api/chat/sessions/{chat_id}/archived', { ...path(id), body: { archived } })),
    rename: (id: string, title: string) =>
      unwrap(api.PUT('/api/chat/sessions/{chat_id}/title', { ...path(id), body: { title } })),
    remove: (id: string) => unwrap(api.DELETE('/api/chat/sessions/{chat_id}/permanent', path(id))),
  }
}

export type ChatsApi = ReturnType<typeof chatsApi>
