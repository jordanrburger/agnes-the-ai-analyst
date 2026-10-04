import { Badge } from '@keboola/design'
import type { Column } from '../../../patterns'
import type { WalletNotice } from '../api/notices'
import { when } from '../format'
import { MUTED } from '../shell/StatusBadge'

export const NOTICE_COLUMNS: Column<WalletNotice>[] = [
  { id: 'time', header: 'Time', cell: (n) => when(n.created_at) },
  { id: 'kind', header: 'Kind', cell: (n) => <Badge color="gray-inverse">{n.kind}</Badge> },
  {
    id: 'notice',
    header: 'Notice',
    cell: (n) => (
      <div className="tw:flex tw:flex-col">
        <strong>{n.title}</strong>
        <span>{n.message}</span>
      </div>
    ),
  },
  {
    id: 'delivered',
    header: 'Delivered',
    cell: (n) => (n.delivered_at ? when(n.delivered_at) : <span className={MUTED}>Pending</span>),
  },
]
