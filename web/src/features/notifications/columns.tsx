import type { Column } from '../../patterns'
import type { NotificationItem } from './api'
import { relativeTime } from './format'

function ItemCell({ item }: { item: NotificationItem }) {
  const unread = !item.read_at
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
      </span>
      {item.body && <span className="tw:text-sm tw:text-foreground">{item.body}</span>}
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
