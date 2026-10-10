import { Badge, Tooltip } from '@keboola/design'
import { AppLink, type Column, type OverflowMenuItem } from '../../patterns'
import { relativeTime } from './filter'
import type { ChatRow } from './types'

export function ChatPills({ row }: { row: ChatRow }) {
  return (
    <span className="tw:inline-flex tw:flex-wrap tw:gap-1">
      {row.pinned ? <Badge color="blue-inverse">Pinned</Badge> : null}
      {row.archived ? <Badge color="gray-inverse">Archived</Badge> : null}
      {!row.owned ? (
        <Tooltip tooltip="A co-drive conversation someone else owns and shared with you — only its owner can pin, rename or delete it.">
          <Badge
            color="amber-inverse"
            aria-label="Shared with you — only its owner can pin, rename or delete it"
          >
            Shared with you
          </Badge>
        </Tooltip>
      ) : row.shared ? (
        <Badge color="amber-inverse">Shared</Badge>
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
        <Badge color={row.agent_kind === 'gone' ? 'gray-inverse' : 'blue-inverse'} aria-hidden>
          {row.agent_initials || '✦'}
        </Badge>
      ) : null}
      <span>{row.agent_label}</span>
    </span>
  )
}

export function WhenCell({ iso, now }: { iso: string; now: Date }) {
  if (!iso) return <span>—</span>
  return (
    <time dateTime={iso} title={`${iso.slice(0, 16).replace('T', ' ')} UTC`}>
      {relativeTime(iso, now)}
    </time>
  )
}

export function chatColumns(now: Date): Column<ChatRow>[] {
  return [
    {
      id: 'title',
      header: 'Conversation',
      cell: (row) => (
        <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-2">
          <AppLink href={row.href} aria-label={row.title}>
            {row.title}
          </AppLink>
          <ChatPills row={row} />
        </span>
      ),
    },
    { id: 'agent', header: 'Agent', cell: (row) => <AgentCell row={row} /> },
    {
      id: 'updated',
      header: 'Last activity',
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
