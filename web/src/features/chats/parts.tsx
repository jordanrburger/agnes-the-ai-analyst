import { Badge, Button, Tooltip } from '@keboola/design'
import { Archive, Pin, Users } from '@keboola/design/icons'
import {
  clock,
  ConversationFlag,
  dayAndClock,
  daysFrom,
  ResourceName,
  shortDate,
  StatusMark,
  Timestamp,
  toDate,
  type Column,
  type ConversationGroup,
  type ConversationRowContent,
  type OverflowMenuItem,
} from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { PINNED_GROUP } from './filter'
import type { ChatRow, ChatView } from './types'

const NOT_YOURS = 'Shared with you — only its owner can pin, rename or delete it'

export function ChatPills({ row, view }: { row: ChatRow; view: ChatView }) {
  return (
    <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-1">
      {row.pinned && view !== 'pinned' ? <Badge color="blue-inverse">Pinned</Badge> : null}
      {row.archived && view !== 'archived' ? <StatusMark tone="stopped" label="Archived" /> : null}
      {!row.owned ? (
        <Tooltip tooltip="A co-drive conversation someone else owns and shared with you — only its owner can pin, rename or delete it.">
          <Badge color="gray-inverse" aria-label={NOT_YOURS}>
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

export function SearchAllButton({
  count,
  onClick,
  quiet = false,
}: {
  count: number
  onClick: () => void
  quiet?: boolean
}) {
  return (
    <Button
      type="button"
      variant={quiet ? 'invisible' : 'secondary'}
      size="small"
      onClick={onClick}
    >
      Show {count} in All
    </Button>
  )
}

export function chatColumns(now: Date, view: ChatView, showAgent: boolean): Column<ChatRow>[] {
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
    ...(showAgent
      ? [
          {
            id: 'agent',
            header: 'Agent',
            compact: 'hide' as const,
            cell: (row: ChatRow) => <AgentCell row={row} />,
          },
        ]
      : []),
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

const ICON = 14

function listTime(iso: string, now: Date) {
  const at = toDate(iso)
  if (!at) return null
  const label = daysFrom(at, now) >= -1 ? clock(at) : shortDate(at, now)
  return <Timestamp value={iso} now={now} label={label} focusable={false} />
}

function listFlags(row: ChatRow, group: ConversationGroup<ChatRow>, view: ChatView) {
  const flags = [
    row.pinned && view !== 'pinned' && group.key !== PINNED_GROUP ? (
      <ConversationFlag key="pinned" icon={<Pin size={ICON} />} label="Pinned" />
    ) : null,
    !row.owned ? (
      <ConversationFlag key="shared" icon={<Users size={ICON} />} label={NOT_YOURS} />
    ) : row.shared && view !== 'shared' ? (
      <ConversationFlag key="shared" icon={<Users size={ICON} />} label="Shared" />
    ) : null,
    row.archived && view !== 'archived' ? (
      <ConversationFlag key="archived" icon={<Archive size={ICON} />} label="Archived" />
    ) : null,
  ].filter(Boolean)
  return flags.length > 0 ? <>{flags}</> : undefined
}

const plainWords = (text: string) =>
  text
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim()

function listPreview(row: ChatRow): string {
  const surface = row.surface !== 'web' ? row.surface_label : null
  const automated = row.unattended ? 'Automated' : null
  const preview =
    plainWords(row.last_message_preview ?? '') === plainWords(row.title)
      ? ''
      : row.last_message_preview
  const parts = preview
    ? [surface, automated, preview]
    : [row.agent_label, row.surface_label, automated]
  return parts.filter(Boolean).join(' · ')
}

export function chatListContent(
  row: ChatRow,
  group: ConversationGroup<ChatRow>,
  view: ChatView,
  now: Date,
): ConversationRowContent {
  return {
    title: row.title,
    href: row.href,
    avatar: (
      <AgentAvatar
        seed={row.agent_id ?? ''}
        kind={row.agent_kind === 'none' ? 'default' : row.agent_kind}
        size={32}
      />
    ),
    preview: listPreview(row),
    time: listTime(row.updated_iso, now),
    flags: listFlags(row, group, view),
  }
}
