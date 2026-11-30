import { EllipsisIcon } from '@keboola/design/icons'
import type { MouseEvent } from 'react'
import { AgentRenameField } from './AgentRenameField'
import { OverflowMenu, type OverflowMenuItem } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { IconButton } from '../../patterns/IconButton'
import { ListRow } from '../../patterns/ListRow'
import { StatusMark } from '../../patterns/StatusMark'
import { agentListHref } from './AgentRow'
import type { RowState } from './activity'
import { agentDisplayName, agentStatus, faceState, rowStatus, type AgentIndexRow } from './model'
import { ROW_MENU_KEYS, useRowMenu } from './useRowMenu'

const plainClick = (e: MouseEvent) =>
  !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0)

export function AgentStatusSlot({ agent }: { agent: AgentIndexRow }) {
  const status = rowStatus(agent)
  return status ? <StatusMark tone={status.tone} label={status.label} quiet compact glyph /> : null
}

export function RowMenuAction({
  name,
  rowMenu,
}: {
  name: string
  rowMenu: ReturnType<typeof useRowMenu>
}) {
  if (rowMenu.items.length === 0) return null
  const label = `More for ${name}`
  return (
    <OverflowMenu
      label={label}
      items={rowMenu.items}
      open={rowMenu.open}
      onOpenChange={rowMenu.setOpen}
      trigger={
        <IconButton
          variant="invisible"
          size="icon"
          label={label}
          tooltip="More actions"
          tabIndex={-1}
        >
          <EllipsisIcon aria-hidden size={16} />
        </IconButton>
      }
    />
  )
}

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
  const rowMenu = useRowMenu(menu)
  if (renaming)
    return (
      <AgentRenameField agent={agent} brand={brand} onRename={onRename} onDone={onRenameDone} />
    )
  const name = agentDisplayName(agent, brand)
  const hasMenu = rowMenu.items.length > 0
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
      trailing={<AgentStatusSlot agent={agent} />}
      action={hasMenu ? <RowMenuAction name={name} rowMenu={rowMenu} /> : undefined}
      actionReveal="hover"
      aria-keyshortcuts={hasMenu ? ROW_MENU_KEYS : undefined}
      onContextMenu={rowMenu.onContextMenu}
      onKeyDown={rowMenu.onKeyDown}
      onClick={(e: MouseEvent<HTMLAnchorElement>) => {
        if (!plainClick(e)) return
        e.preventDefault()
        onOpen(agent)
      }}
    />
  )
}
