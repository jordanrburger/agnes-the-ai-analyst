import { useQueryClient } from '@tanstack/react-query'
import { useEffect, type MouseEvent } from 'react'
import { AppLink, KindTile } from '../../patterns'
import type { CreatedAgentResult } from './createdAgentResult'
import { reloadRail, sameOriginParent } from './railBridge'

const isPlainClick = (event: MouseEvent<HTMLAnchorElement>) =>
  !(event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0)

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
  const openInParent = (event: MouseEvent<HTMLAnchorElement>) => {
    if (!parent || !isPlainClick(event)) return
    event.preventDefault()
    parent.location.assign(agent.href)
  }
  return (
    <section aria-label="Agent created in this conversation">
      <AppLink
        href={agent.href}
        onClick={openInParent}
        className="card-lift tw:flex tw:items-center tw:gap-3 tw:border tw:border-border tw:bg-card tw:p-3 tw:text-foreground tw:no-underline"
        style={{ borderRadius: 'var(--ds-radius-card)' }}
      >
        <KindTile kind="agent" size={28} />
        <span className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
          <span className="tw:text-sm tw:font-medium tw:break-words">{agent.name}</span>
          <span className="tw:text-xs tw:text-muted-foreground">Open the agent’s conversation</span>
        </span>
      </AppLink>
    </section>
  )
}
