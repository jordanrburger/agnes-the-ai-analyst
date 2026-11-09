import { StarIcon } from '@keboola/design/icons'
import type { MouseEvent } from 'react'
import { OverflowMenu, type OverflowMenuItem } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { ListRow } from '../../patterns/ListRow'
import { StatusMark } from '../../patterns/StatusMark'
import { agentListHref } from './AgentRow'
import { needsYouMark } from './activity'
import { agentStatus, faceState, type AgentIndexRow } from './model'
import { useRowMenu } from './useRowMenu'

const plainClick = (e: MouseEvent) =>
  !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0)

export function AgnesRow({
  agent,
  brand,
  open,
  unread,
  menu,
  onOpen,
}: {
  agent: AgentIndexRow
  brand: string
  open: boolean
  unread: boolean
  menu: OverflowMenuItem[]
  onOpen: (agent: AgentIndexRow) => void
}) {
  const mark = needsYouMark(agent)
  const rowMenu = useRowMenu(menu)
  return (
    <div className="agents-simple__agnes">
      <ListRow
        href={agentListHref(agent.id)}
        size="hero"
        selected={open}
        unread={unread}
        action={
          rowMenu.items.length > 0 ? (
            <OverflowMenu
              label={`More for ${brand}`}
              tooltip="More actions"
              items={rowMenu.items}
              open={rowMenu.open}
              onOpenChange={rowMenu.setOpen}
            />
          ) : undefined
        }
        actionReveal="hover"
        onContextMenu={rowMenu.onContextMenu}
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
        trailing={mark ? <StatusMark tone={mark.tone} label={mark.label} compact /> : undefined}
        onClick={(e: MouseEvent<HTMLAnchorElement>) => {
          if (!plainClick(e)) return
          e.preventDefault()
          onOpen(agent)
        }}
      />
    </div>
  )
}
