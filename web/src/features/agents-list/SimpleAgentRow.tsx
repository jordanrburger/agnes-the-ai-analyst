import { useState, type MouseEvent } from 'react'
import { AgentRenameField } from './AgentRenameField'
import { OverflowMenu, type OverflowMenuItem } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { ListRow } from '../../patterns/ListRow'
import { StatusMark } from '../../patterns/StatusMark'
import { agentListHref } from './AgentRow'
import type { RowState } from './activity'
import { agentDisplayName, agentStatus, faceState, type AgentIndexRow } from './model'

const plainClick = (e: MouseEvent) =>
  !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0)

export interface SimpleAgentRowProps {
  agent: AgentIndexRow
  brand: string
  open: boolean
  state: RowState
  renaming: boolean
  menu: OverflowMenuItem[]
  onOpen: (agent: AgentIndexRow) => void
  onRename: (agent: AgentIndexRow, name: string) => void
  onRenameDone: () => void
}

export function SimpleAgentRow({
  agent,
  brand,
  open,
  state,
  renaming,
  menu,
  onOpen,
  onRename,
  onRenameDone,
}: SimpleAgentRowProps) {
  const [menuOpen, setMenuOpen] = useState(false)
  if (renaming)
    return (
      <AgentRenameField agent={agent} brand={brand} onRename={onRename} onDone={onRenameDone} />
    )
  const name = agentDisplayName(agent, brand)
  const items = menu.map((item) => ({
    ...item,
    onSelect: () => {
      setMenuOpen(false)
      item.onSelect?.()
    },
  }))
  return (
    <ListRow
      href={agentListHref(agent.id)}
      selected={open}
      unread={state.unread}
      data-agent-row={agent.id}
      clamp={1}
      mark={
        <AgentAvatar
          seed={agent.id}
          size={28}
          state={faceState(agentStatus(agent))}
          look={agent.avatar}
        />
      }
      title={name}
      sub={state.preview ?? undefined}
      trailing={
        state.needsYou ? (
          <StatusMark tone={state.needsYou.tone} label={state.needsYou.label} compact />
        ) : undefined
      }
      action={
        items.length > 0 ? (
          <OverflowMenu
            label={`More for ${name}`}
            items={items}
            open={menuOpen}
            onOpenChange={setMenuOpen}
          />
        ) : undefined
      }
      actionReveal="hover"
      onContextMenu={(e) => {
        if (items.length === 0) return
        e.preventDefault()
        setMenuOpen(true)
      }}
      onClick={(e: MouseEvent<HTMLAnchorElement>) => {
        if (!plainClick(e)) return
        e.preventDefault()
        onOpen(agent)
      }}
    />
  )
}
