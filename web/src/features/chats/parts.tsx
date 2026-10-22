import { Badge, Button, Tooltip } from '@keboola/design'
import {
  dayAndClock,
  ResourceName,
  Timestamp,
  type Column,
  type OverflowMenuItem,
} from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import type { ChatRow, ChatView } from './types'

export function ChatPills({ row, view }: { row: ChatRow; view: ChatView }) {
  return (
    <span className="tw:inline-flex tw:flex-wrap tw:gap-1">
      {row.pinned && view !== 'pinned' ? <Badge color="blue-inverse">Pinned</Badge> : null}
      {row.archived && view !== 'archived' ? <Badge color="gray-inverse">Archived</Badge> : null}
      {!row.owned ? (
        <Tooltip tooltip="A co-drive conversation someone else owns and shared with you — only its owner can pin, rename or delete it.">
          <Badge
            color="gray-inverse"
            aria-label="Shared with you — only its owner can pin, rename or delete it"
          >
            Shared with you
          </Badge>
        </Tooltip>
      ) : row.shared && view !== 'shared' ? (
        <Badge color="gray-inverse">Shared</Badge>
      ) : null}
      {row.surface !== 'web' ? <Badge color="gray-inverse">{row.surface_label}</Badge> : null}
      {row.unattended ? <Badge color="gray-inverse">Automated</Badge> : null}
    </span>
  )
}

export function AgentCell({ row }: { row: ChatRow }) {
  return (
    <span className="tw:inline-flex tw:items-center tw:gap-2">
      {row.agent_kind !== 'none' ? (
        <AgentAvatar seed={row.agent_id ?? ''} kind={row.agent_kind} size={20} />
      ) : null}
      <span>{row.agent_label}</span>
    </span>
  )
}

export function WhenCell({ iso, now }: { iso: string; now: Date }) {
  return <Timestamp value={iso} now={now} label={dayAndClock(iso, now)} />
}

export function SearchAllButton({ count, onClick }: { count: number; onClick: () => void }) {
  return (
    <Button type="button" variant="secondary" size="small" onClick={onClick}>
      Show {count} in All
    </Button>
  )
}

export function chatColumns(now: Date, view: ChatView): Column<ChatRow>[] {
  return [
    {
      id: 'title',
      header: 'Conversation',
      className: 'tw:w-full',
      cell: (row) => (
        <ResourceName
          title={row.title}
          href={row.href}
          flags={<ChatPills row={row} view={view} />}
        />
      ),
    },
    { id: 'agent', header: 'Agent', compact: 'hide', cell: (row) => <AgentCell row={row} /> },
    {
      id: 'updated',
      header: 'Last activity',
      className: 'tw:whitespace-nowrap',
      cell: (row) => <WhenCell iso={row.updated_iso} now={now} />,
    },
  ]
}

export interface RowHandlers {
  pin: (row: ChatRow, pinned: boolean) => void
  rename: (row: ChatRow) => void
  archive: (row: ChatRow) => void
  restore: (row: ChatRow) => void
  remove: (row: ChatRow) => void
}

export function rowMenuItems(row: ChatRow, on: RowHandlers): OverflowMenuItem[] {
  const items: OverflowMenuItem[] = []
  if (!row.archived)
    items.push({ label: row.pinned ? 'Unpin' : 'Pin', onSelect: () => on.pin(row, !row.pinned) })
  items.push({ label: 'Rename', onSelect: () => on.rename(row) })
  items.push(
    row.archived
      ? { label: 'Restore', onSelect: () => on.restore(row) }
      : { label: 'Archive', onSelect: () => on.archive(row) },
  )
  items.push({ label: 'Delete', danger: true, onSelect: () => on.remove(row) })
  return items
}
