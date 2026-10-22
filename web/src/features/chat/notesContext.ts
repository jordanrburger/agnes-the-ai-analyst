import type { ChatApi } from './api'

export interface NotesContext {
  client: ChatApi
  chatId: string | null
  agentId: string | null
}
