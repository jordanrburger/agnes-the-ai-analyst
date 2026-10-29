import { useQuery } from '@tanstack/react-query'
import type { chatApi } from './api'

export interface AgentConversationState {
  readOnly: boolean
  liveSessionId: string | null
  settled: boolean
}

export const useAgentConversation = (
  client: ReturnType<typeof chatApi>,
  agentRef: string | null,
  chatId: string | null,
  enabled: boolean,
): AgentConversationState => {
  const active = enabled && agentRef !== null && chatId !== null
  const query = useQuery({
    queryKey: ['chat', 'agent-conversations', agentRef, chatId],
    queryFn: () => client.agentConversations(agentRef ?? ''),
    enabled: active,
    retry: false,
    staleTime: 15_000,
    meta: { errorShownInline: true },
  })
  const row = query.data?.items.find((item) => item.id === chatId)
  return {
    readOnly: row !== undefined && (row.archived || !row.live),
    liveSessionId: query.data?.live_session_id ?? null,
    settled: !active || !query.isPending,
  }
}
