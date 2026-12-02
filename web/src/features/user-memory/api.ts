import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'

export type MemoryRow = components['schemas']['MemoryRow']
export type PromotionDraft = components['schemas']['MemoryPromotionDraft']
export type NoteList = { rows: MemoryRow[]; canSuggest: boolean }
export type MemoryAction = components['schemas']['MemoryActionRequest']['action']
export type WriteMode = 'off' | 'propose' | 'auto'
export type AgentRow = {
  id: string
  is_default?: boolean
  owner_user_id?: string
  memory_write_mode?: string | null
}

export function userMemoryApi(api: ApiClient) {
  return {
    defaultAgent: async (userId: string): Promise<AgentRow | null> => {
      const body = (await unwrap(api.GET('/api/v1/agents'))) as
        | { data?: AgentRow[] }
        | AgentRow[]
        | null
      const rows = Array.isArray(body) ? body : (body?.data ?? [])
      return rows.find((a) => a.is_default === true && a.owner_user_id === userId) ?? null
    },
    list: async (agentId: string): Promise<NoteList> => {
      const body = await unwrap(
        api.GET('/api/v1/agents/{agent_id}/memories', {
          params: { path: { agent_id: agentId } },
        }),
      )
      return { rows: body.data, canSuggest: body.can_suggest === true }
    },
    draft: (agentId: string, memoryId: string): Promise<PromotionDraft> =>
      unwrap(
        api.POST('/api/v1/agents/{agent_id}/memories/{memory_id}/promotion-draft', {
          params: { path: { agent_id: agentId, memory_id: memoryId } },
        }),
      ),
    add: (agentId: string, content: string): Promise<MemoryRow> =>
      unwrap(
        api.POST('/api/v1/agents/{agent_id}/memories', {
          params: { path: { agent_id: agentId } },
          body: { content },
        }),
      ),
    act: (agentId: string, memoryId: string, action: MemoryAction, content?: string) =>
      unwrap(
        api.PATCH('/api/v1/agents/{agent_id}/memories/{memory_id}', {
          params: { path: { agent_id: agentId, memory_id: memoryId } },
          body: content === undefined ? { action } : { action, content },
        }),
      ),
    remove: (agentId: string, memoryId: string) =>
      unwrap(
        api.DELETE('/api/v1/agents/{agent_id}/memories/{memory_id}', {
          params: { path: { agent_id: agentId, memory_id: memoryId } },
        }),
      ),
    questionOffers: async (): Promise<boolean | null> => {
      const { data, response } = await api.GET('/api/me/preferences/question-offers')
      if (response.status === 404) return null
      if (!response.ok || !data) throw new Error(`${response.status} ${response.statusText}`.trim())
      return data.question_offers
    },
    setQuestionOffers: async (on: boolean): Promise<boolean> =>
      (
        await unwrap(
          api.PUT('/api/me/preferences/question-offers', { body: { question_offers: on } }),
        )
      ).question_offers,
    setMode: (agentId: string, mode: WriteMode) =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}', {
          params: { path: { agent_id: agentId } },
          body: { memory_write_mode: mode },
        }),
      ),
  }
}
