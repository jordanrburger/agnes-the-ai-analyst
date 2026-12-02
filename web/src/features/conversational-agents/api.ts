import type { ApiClient } from '../../api/client'
import { ApiError, irreversible } from '../../api/errors'
import type { components } from '../../api/schema'

export type ConversationalAgentUndo = components['schemas']['ConversationalAgentUndoOut']

export function conversationalAgentsApi(api: ApiClient) {
  return {
    undo: (agentId: string): Promise<ConversationalAgentUndo> =>
      irreversible(
        api.POST('/api/v1/conversational-agents/{agent_id}/undo', {
          params: { path: { agent_id: agentId } },
        }),
      ),
  }
}

export type ConversationalAgentsClient = ReturnType<typeof conversationalAgentsApi>

export function undoErrorCode(error: unknown): string | undefined {
  if (!(error instanceof ApiError)) return undefined
  const detail = error.detail
  if (!detail || typeof detail !== 'object' || !('code' in detail)) return undefined
  return typeof detail.code === 'string' ? detail.code : undefined
}
