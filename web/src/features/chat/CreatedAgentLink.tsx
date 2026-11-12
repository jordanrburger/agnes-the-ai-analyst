import { Card } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, type MouseEvent } from 'react'
import { AppLink, KindTile } from '../../patterns'
import type { CreatedAgentResult } from './createdAgentResult'
import { AGENT_CREATED_MESSAGE, tellParent } from '../agent-conversation/model'
import { reloadRail, sameOriginParent } from './railBridge'

const isPlainClick = (event: MouseEvent<HTMLAnchorElement>) =>
  !(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0)

export const CreatedAgentLink = ({ agent }: { agent: CreatedAgentResult }) => {
  const queryClient = useQueryClient()
  const parent = sameOriginParent()
  useEffect(() => {
    void queryClient.invalidateQueries({ queryKey: ['agents-index'] })
    void queryClient.invalidateQueries({ queryKey: ['chat', 'agents'] })
    void queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] })
    void queryClient.invalidateQueries({ queryKey: ['chat', 'rail'] })
    reloadRail()
    tellParent({ type: AGENT_CREATED_MESSAGE, agentId: agent.agentId })
  }, [queryClient, agent.agentId])
  const openInParent = (event: MouseEvent<HTMLAnchorElement>) => {
    if (!parent || !isPlainClick(event)) return
    event.preventDefault()
    parent.location.assign(agent.href)
  }
  return (
    <section aria-label="Agent created in this conversation">
      <Card
        asChild
        bordered
        padding="small"
        className="card-lift tw:flex-row tw:items-center tw:justify-start tw:gap-3 tw:text-left"
      >
        <AppLink href={agent.href} onClick={openInParent}>
          <KindTile kind="agent" size={28} />
          <span className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
            <span className="tw:text-sm tw:font-medium tw:wrap-anywhere">{agent.name}</span>
            <span className="tw:text-xs tw:text-muted-foreground">
              Open the agent’s conversation
            </span>
          </span>
        </AppLink>
      </Card>
    </section>
  )
}
