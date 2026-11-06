import { Card } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { IndexCardLink, KindTile } from '../../patterns'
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
    <section aria-label="Agent created in this conversation">
      <Card bordered padding="small" className="card-lift">
        <IndexCardLink
          href={agent.href}
          onActivate={parent ? () => parent.location.assign(agent.href) : undefined}
          title={
            <span className="tw:flex tw:items-center tw:gap-3">
              <KindTile kind="agent" size={28} />
              <span className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
                <span className="tw:text-sm tw:font-medium">{agent.name}</span>
                <span className="tw:text-xs tw:font-normal tw:text-muted-foreground">
                  Open the agent’s conversation
                </span>
              </span>
            </span>
          }
        />
      </Card>
    </section>
  )
}
