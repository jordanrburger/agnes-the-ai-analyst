import { StarIcon } from '@keboola/design/icons'
import type { MouseEvent } from 'react'
import type { OverflowMenuItem } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { ListRow } from '../../patterns/ListRow'
import { agentListHref } from './AgentRow'
import { agentStatus, faceState, rowStatus, type AgentIndexRow } from './model'
import { AgentStatusSlot, RowMenuAction, TopicArrow, type TopicToggle } from './SimpleAgentRow'
import { ROW_MENU_KEYS, useRowMenu } from './useRowMenu'

const plainClick = (e: MouseEvent) =>
  !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0)

export function AgnesRow({
  agent,
  brand,
  open,
  unread,
  menu,
  onOpen,
  topicToggle,
}: {
  agent: AgentIndexRow
  brand: string
  open: boolean
  unread: boolean
  menu: OverflowMenuItem[]
  onOpen: (agent: AgentIndexRow) => void
  topicToggle?: TopicToggle
}) {
  const rowMenu = useRowMenu(menu)
  const hasMenu = rowMenu.items.length > 0
  return (
    <div className="agents-simple__agnes">
      <ListRow
        href={agentListHref(agent.id)}
        size="hero"
        selected={open}
        unread={unread}
        action={
          hasMenu || topicToggle ? (
            <>
              {topicToggle ? (
                <TopicArrow name={brand} toggle={topicToggle} compact={false} />
              ) : null}
              {hasMenu ? <RowMenuAction name={brand} rowMenu={rowMenu} /> : null}
            </>
          ) : undefined
        }
        actionReveal="hover"
        aria-keyshortcuts={hasMenu ? ROW_MENU_KEYS : undefined}
        onContextMenu={rowMenu.onContextMenu}
        onKeyDown={rowMenu.onKeyDown}
        data-agent-row={agent.id}
        mark={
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
        }
        title={brand}
        sub="Your default agent"
        trailing={rowStatus(agent) ? <AgentStatusSlot agent={agent} /> : undefined}
        onClick={(e: MouseEvent<HTMLAnchorElement>) => {
          if (!plainClick(e)) return
          e.preventDefault()
          onOpen(agent)
        }}
      />
    </div>
  )
}
