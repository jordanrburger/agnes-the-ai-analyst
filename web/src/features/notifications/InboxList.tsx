import { Badge } from '@keboola/design'
import { Link } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import type { NotificationItem } from './api'
import { isHandled, type CellState } from './state'
import { activityAt, relativeTime } from './format'
import type { InboxSearch } from './inboxSearch'
import { kindStyle, queueArea } from './kinds'

export interface InboxGroup {
  key: string
  label: string | null
  rows: NotificationItem[]
}

export interface InboxListProps {
  search: InboxSearch
  groups: InboxGroup[]
  openId: string | undefined
  state: CellState
  now: Date
  onOpen: (item: NotificationItem) => void
  rowRef: (id: string, el: HTMLAnchorElement | null) => void
  footer?: ReactNode
}

const ROW =
  'tw:flex tw:items-start tw:gap-3 tw:border-b tw:border-border tw:px-4 tw:py-2 tw:text-foreground tw:no-underline'
const ONE_LINE = { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } as const
const TWO_LINES = {
  overflow: 'hidden',
  display: '-webkit-box',
  WebkitLineClamp: 2,
  WebkitBoxOrient: 'vertical',
} as const
const DOT = {
  width: 8,
  height: 8,
  borderRadius: 999,
  flex: '0 0 auto',
  marginTop: 6,
  background: 'currentColor',
} as const

export function contextLine(item: NotificationItem, hideLabel: boolean): string {
  const label = kindStyle(item.kind).label
  if (item.kind === 'admin_queue' && !isHandled(item)) return queueArea(item.url)
  const detail =
    isHandled(item) && item.resolution
      ? item.resolution
      : (item.body ?? (item.kind === 'admin_queue' ? null : item.reason))
  if (hideLabel) return detail ?? label
  return detail ? `${label} · ${detail}` : label
}

function InboxRow({
  item,
  open,
  state,
  now,
  search,
  onOpen,
  rowRef,
}: {
  item: NotificationItem
  open: boolean
  state: CellState
  now: Date
  search: InboxSearch
  onOpen: (item: NotificationItem) => void
  rowRef: (id: string, el: HTMLAnchorElement | null) => void
}) {
  const { Icon } = kindStyle(item.kind)
  const isNew = state.isNew(item)
  const handled = isHandled(item)
  const at = activityAt(item)
  const absolute = new Date(at).toLocaleString()
  return (
    <Link
      to="/inbox"
      search={{ ...search, item: item.id }}
      ref={(el) => rowRef(item.id, el)}
      data-inbox-row={item.id}
      aria-current={open ? 'true' : undefined}
      className={open ? `${ROW} tw:bg-primary/10` : `${ROW} tw:hover:bg-muted`}
      onClick={(event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
        event.preventDefault()
        onOpen(item)
      }}
    >
      <span className="tw:mt-0.5 tw:flex tw:size-8 tw:shrink-0 tw:items-center tw:justify-center tw:rounded-md tw:bg-muted tw:text-muted-foreground">
        <Icon className="tw:size-4" aria-hidden />
      </span>
      <span className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col">
        <span className="tw:flex tw:min-w-0 tw:items-start tw:gap-2">
          {isNew && <span className="tw:text-primary" style={DOT} aria-hidden data-new-dot />}
          <span
            className={
              isNew
                ? 'tw:text-sm tw:font-semibold tw:text-foreground'
                : handled
                  ? 'tw:text-sm tw:text-muted-foreground'
                  : 'tw:text-sm tw:text-foreground'
            }
            style={TWO_LINES}
            title={item.title}
          >
            {item.title}
          </span>
        </span>
        <span className="tw:text-xs tw:text-muted-foreground" style={ONE_LINE}>
          {contextLine(item, state.hideLabel?.(item) ?? false)}
        </span>
      </span>
      <span className="tw:flex tw:shrink-0 tw:flex-col tw:items-end tw:gap-1">
        <time className="tw:text-xs tw:text-muted-foreground" dateTime={at} title={absolute}>
          <span aria-hidden>{relativeTime(at, now)}</span>
          <span className="tw:sr-only">{absolute}</span>
        </time>
        {isNew && (
          <Badge variant="pill" color="blue-inverse">
            New
          </Badge>
        )}
        {handled && (
          <Badge variant="pill" color="green-inverse">
            Handled
          </Badge>
        )}
      </span>
    </Link>
  )
}

export function InboxList({
  search,
  groups,
  openId,
  state,
  now,
  onOpen,
  rowRef,
  footer,
}: InboxListProps) {
  return (
    <div className="tw:flex tw:flex-col">
      {groups.map((group) => (
        <section key={group.key} aria-label={group.label ?? undefined}>
          {group.label && (
            <h2 className="tw:border-b tw:border-border tw:px-4 tw:pt-4 tw:pb-2 tw:text-xs tw:font-medium tw:uppercase tw:tracking-wide tw:text-muted-foreground">
              {group.label}
            </h2>
          )}
          <ul className="tw:m-0 tw:list-none tw:p-0">
            {group.rows.map((item) => (
              <li key={item.id}>
                <InboxRow
                  item={item}
                  open={item.id === openId}
                  state={state}
                  now={now}
                  search={search}
                  onOpen={onOpen}
                  rowRef={rowRef}
                />
              </li>
            ))}
          </ul>
        </section>
      ))}
      {footer}
    </div>
  )
}
