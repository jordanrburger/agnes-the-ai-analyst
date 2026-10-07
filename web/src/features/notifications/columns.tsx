import { Badge } from '@keboola/design'
import type { Column } from '../../patterns'
import type { NotificationItem } from './api'
import { relativeTime } from './format'

export function isHandled(item: NotificationItem): boolean {
  return Boolean(item.resolved_at)
}

export function isUnread(item: NotificationItem): boolean {
  return !item.read_at && !isHandled(item)
}

function ItemCell({ item }: { item: NotificationItem }) {
  const unread = isUnread(item)
  const handled = isHandled(item)
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <span
        className={
          unread
            ? 'tw:text-sm tw:font-semibold tw:text-foreground'
            : 'tw:text-sm tw:text-muted-foreground'
        }
      >
        {unread && <span className="tw:sr-only">Unread: </span>}
        {item.title}
        {handled && (
          <>
            {' '}
            <Badge variant="pill" color="gray-inverse">
              Handled
            </Badge>
          </>
        )}
      </span>
      {item.body && (
        <span
          className={
            handled ? 'tw:text-sm tw:text-muted-foreground' : 'tw:text-sm tw:text-foreground'
          }
        >
          {item.body}
        </span>
      )}
      <span className="tw:text-xs tw:text-muted-foreground">{item.reason}</span>
    </div>
  )
}

export function notificationColumns(now: Date): Column<NotificationItem>[] {
  return [
    {
      id: 'item',
      header: 'Notification',
      cell: (item) => <ItemCell item={item} />,
    },
    {
      id: 'when',
      header: 'When',
      cell: (item) => (
        <time className="tw:text-xs tw:text-muted-foreground" dateTime={item.created_at}>
          {relativeTime(item.created_at, now)}
        </time>
      ),
      col: { width: '9rem' },
    },
  ]
}
