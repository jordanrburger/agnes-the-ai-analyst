import type { MouseEvent } from 'react'
import { AppLink } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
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
  focusable,
  onOpen,
}: {
  agent: AgentIndexRow
  brand: string
  open: boolean
  focusable: boolean
  onOpen: (agent: AgentIndexRow) => void
}) {
  const mark = needsYouMark(agent)
  return (
    <AppLink
      href={agentListHref(agent.id)}
      className="agents-simple__agnes"
      aria-current={open ? 'true' : undefined}
      tabIndex={focusable ? 0 : -1}
      data-agent-row={agent.id}
      onClick={(e) => {
        if (!plainClick(e)) return
        e.preventDefault()
        onOpen(agent)
      }}
    >
      <AgentAvatar seed={agent.id} kind="default" size={48} state={faceState(agentStatus(agent))} />
      <span className="agents-simple__agnes-name">{brand}</span>
      {mark ? (
        <span className="agents-simple__agnes-mark">
          <StatusMark tone={mark.tone} label={mark.label} compact bare />
        </span>
      ) : null}
    </AppLink>
  )
}
