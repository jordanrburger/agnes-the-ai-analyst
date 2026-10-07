import { Badge } from '@keboola/design'
import type { ReactNode } from 'react'
import type { Column } from '../../patterns'
import type { NotificationItem } from './api'
import { activityAt, relativeTime } from './format'
import { kindStyle } from './kinds'

export function isHandled(item: NotificationItem): boolean {
  return Boolean(item.resolved_at)
}

export function isUnread(item: NotificationItem): boolean {
  return !item.read_at && !isHandled(item)
}

export interface CellState {
  isNew: (item: NotificationItem) => boolean
  hideLabel?: (item: NotificationItem) => boolean
}

export function NotificationCell({
  item,
  state,
  trailing,
}: {
  item: NotificationItem
  state: CellState
  trailing?: ReactNode
}) {
  const { label, Icon } = kindStyle(item.kind)
  const isNew = state.isNew(item)
  const handled = isHandled(item)
  const showReason = item.kind !== 'admin_queue'
  return (
    <div className="tw:flex tw:items-start tw:gap-3">
      <span className="tw:mt-0.5 tw:flex tw:size-8 tw:shrink-0 tw:items-center tw:justify-center tw:rounded-md tw:bg-muted tw:text-muted-foreground">
        <Icon className="tw:size-4" aria-hidden />
      </span>
      <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
        <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-xs tw:font-medium tw:uppercase tw:tracking-wide tw:text-muted-foreground">
          {!state.hideLabel?.(item) && label}
          {isNew && (
            <Badge variant="pill" color="blue-inverse">
              New
            </Badge>
          )}
          {handled && (
            <Badge variant="pill" color="green-inverse">
              {item.resolution ? `Handled: ${item.resolution}` : 'Handled'}
            </Badge>
          )}
          {trailing && (
            <span className="tw:ml-auto tw:normal-case tw:tracking-normal">{trailing}</span>
          )}
        </span>
        <span
          className={
            isNew
              ? 'tw:text-sm tw:font-semibold tw:text-foreground'
              : handled
                ? 'tw:text-sm tw:text-muted-foreground'
                : 'tw:text-sm tw:text-foreground'
          }
        >
          {item.title}
        </span>
        {item.body && <span className="tw:text-sm tw:text-muted-foreground">{item.body}</span>}
        {showReason && <span className="tw:text-xs tw:text-muted-foreground">{item.reason}</span>}
      </div>
    </div>
  )
}

function When({ item, now }: { item: NotificationItem; now: Date }) {
  const at = activityAt(item)
  const absolute = new Date(at).toLocaleString()
  return (
    <time className="tw:text-xs tw:text-muted-foreground" dateTime={at} title={absolute}>
      <span aria-hidden>{relativeTime(at, now)}</span>
      <span className="tw:sr-only">{absolute}</span>
    </time>
  )
}

export function notificationColumns(now: Date, state: CellState): Column<NotificationItem>[] {
  return [
    {
      id: 'item',
      header: 'Notification',
      cell: (item) => <NotificationCell item={item} state={state} />,
    },
    {
      id: 'when',
      header: 'When',
      cell: (item) => <When item={item} now={now} />,
      col: { width: '9rem' },
    },
  ]
}

export function notificationCard(now: Date, state: CellState) {
  return function NotificationCard(item: NotificationItem) {
    return <NotificationCell item={item} state={state} trailing={<When item={item} now={now} />} />
  }
}
