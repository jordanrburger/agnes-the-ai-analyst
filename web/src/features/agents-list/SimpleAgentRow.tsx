import { ChevronDown, ChevronRight, EllipsisIcon } from '@keboola/design/icons'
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
import { pluralize } from '../../patterns/pluralize'

const plainClick = (e: MouseEvent) =>
  !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0)

export function AgentStatusSlot({ agent }: { agent: AgentIndexRow }) {
  const status = rowStatus(agent)
  return status ? <StatusMark tone={status.tone} label={status.label} quiet compact glyph /> : null
}

export function RowMenuAction({
  name,
  rowMenu,
  compact = false,
}: {
  name: string
  rowMenu: ReturnType<typeof useRowMenu>
  compact?: boolean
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
          size={compact ? 'icon-xs' : 'icon'}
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

export interface TopicToggle {
  expanded: boolean
  count: number
  onToggle: () => void
}

export function TopicArrow({
  name,
  toggle,
  compact,
}: {
  name: string
  toggle: TopicToggle
  compact: boolean
}) {
  const label = toggle.expanded
    ? `Hide topics of ${name}`
    : `Show ${pluralize(toggle.count, 'topic')} of ${name}`
  return (
    <span className="agents-topic-toggle">
      <IconButton
        variant="invisible"
        size={compact ? 'icon-xs' : 'icon-sm'}
        label={label}
        tooltip={toggle.expanded ? 'Hide topics' : pluralize(toggle.count, 'topic')}
        aria-expanded={toggle.expanded}
        onClick={toggle.onToggle}
      >
        {toggle.expanded ? (
          <ChevronDown aria-hidden size={16} />
        ) : (
          <ChevronRight aria-hidden size={16} />
        )}
      </IconButton>
    </span>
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
  topicToggle?: TopicToggle
  compact?: boolean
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
  topicToggle,
  compact = false,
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
          size={compact ? 20 : 28}
          state={faceState(agentStatus(agent))}
          look={agent.avatar}
        />
      }
      title={name}
      sub={state.preview ?? undefined}
      trailing={<AgentStatusSlot agent={agent} />}
      action={
        hasMenu || topicToggle ? (
          <>
            {topicToggle ? <TopicArrow name={name} toggle={topicToggle} compact={compact} /> : null}
            <RowMenuAction name={name} rowMenu={rowMenu} compact={compact} />
          </>
        ) : undefined
      }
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
