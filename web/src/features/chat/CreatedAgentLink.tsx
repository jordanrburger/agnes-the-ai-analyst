import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { RelatedList } from '../../patterns'
import type { CreatedAgentResult } from './createdAgentResult'
import { reloadRail, sameOriginParent } from './railBridge'

export const CreatedAgentLink = ({ agent }: { agent: CreatedAgentResult }) => {
  const queryClient = useQueryClient()
  const parent = sameOriginParent()
  useEffect(() => {
    void queryClient.invalidateQueries({ queryKey: ['agents-index'] })
    void queryClient.invalidateQueries({ queryKey: ['chat', 'agents'] })
    void queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] })
    void queryClient.invalidateQueries({ queryKey: ['chat', 'rail'] })
    reloadRail()
  }, [queryClient, agent.agentId])
  return (
    <RelatedList
      label="Agent created in this conversation"
      onSelect={parent ? ({ href }) => parent.location.assign(href) : undefined}
      items={[
        {
          kind: 'agent',
          label: agent.name,
          href: agent.href,
          meta: 'Open the agent’s conversation',
        },
      ]}
    />
  )
}
