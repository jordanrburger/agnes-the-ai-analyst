import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { useAgentConversationHost } from '../agent-conversation/host'
import { refreshAgent } from './useChangeActions'

export function AgentRefreshSync({ agentId }: { agentId: string }) {
  const queryClient = useQueryClient()
  const host = useAgentConversationHost()
  useEffect(() => {
    refreshAgent(queryClient, agentId, host)
  }, [queryClient, agentId, host])
  return null
}
