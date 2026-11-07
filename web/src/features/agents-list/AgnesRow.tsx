import { StarIcon } from '@keboola/design/icons'
import type { MouseEvent } from 'react'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { AppLink } from '../../patterns/AppLink'
import { StatusMark } from '../../patterns/StatusMark'
import { agentListHref } from './AgentRow'
import { needsYouMark } from './activity'
import { agentStatus, faceState, type AgentIndexRow } from './model'

const plainClick = (e: MouseEvent) =>
  !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0)

export function AgnesRow({
  agent,
  brand,
  open,
  onOpen,
}: {
  agent: AgentIndexRow
  brand: string
  open: boolean
  onOpen: (agent: AgentIndexRow) => void
}) {
  const mark = needsYouMark(agent)
  return (
    <AppLink
      className="agents-simple__agnes"
      href={agentListHref(agent.id)}
      aria-current={open ? 'true' : undefined}
      data-agent-row={agent.id}
      onClick={(e: MouseEvent<HTMLAnchorElement>) => {
        if (!plainClick(e)) return
        e.preventDefault()
        onOpen(agent)
      }}
    >
      <span className="agents-simple__agnes-face">
        <AgentAvatar
          seed={agent.id}
          kind="default"
          size={76}
          state={faceState(agentStatus(agent))}
        />
        <span className="agents-simple__agnes-badge" aria-hidden>
          <StarIcon size={12} />
        </span>
      </span>
      <span className="agents-simple__agnes-name">{brand}</span>
      <span className="agents-simple__agnes-role">Your default agent</span>
      {mark ? <StatusMark tone={mark.tone} label={mark.label} compact /> : null}
    </AppLink>
  )
}
