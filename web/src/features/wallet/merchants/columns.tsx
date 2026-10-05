import { Badge } from '@keboola/design'
import type { ComponentProps } from 'react'
import type { Column } from '../../../patterns'
import type { Merchant } from '../api/merchants'
import { MUTED } from '../shell/StatusBadge'
import { AgentName, PersonName, money, utcText } from '../ui'
import { merchantHref } from '../detail/hrefs'
import { SpaLink } from '../purchases/SpaLink'
import { ceilingText, merchantName, merchantStatus, safeOriginHref, statusText } from './status'

type BadgeColor = ComponentProps<typeof Badge>['color']

const STATUS_COLOR: Record<string, BadgeColor> = {
  observed: 'gray-inverse',
  promoted: 'green-inverse',
  blocked: 'red',
}

function Origin({ origin }: { origin: string }) {
  const href = safeOriginHref(origin)
  if (!href) return <span className={`${MUTED} tw:break-all`}>{origin}</span>
  return (
    <a className="tw:break-all" href={href} target="_blank" rel="noopener noreferrer">
      {origin}
      <span className="tw:sr-only"> (opens in a new tab)</span>
    </a>
  )
}

function Limits({ m }: { m: Merchant }) {
  const status = merchantStatus(m)
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      <Badge color={STATUS_COLOR[m.status] ?? 'gray-inverse'}>{statusText(m)}</Badge>
      {status === 'promoted' && <span>{ceilingText(m)}</span>}
      {status === 'blocked' && m.status_reason && <span>{m.status_reason}</span>}
      {status !== 'observed' && m.status_changed_by && (
        <span className={MUTED}>
          Changed by <PersonName person={m.status_changed_by} />
          {m.status_changed_at ? ` on ${utcText(m.status_changed_at)}` : ''}
        </span>
      )}
      {m.published_max_usd && (
        <span className={MUTED}>{`Asks at most ${money(m.published_max_usd)} a purchase`}</span>
      )}
    </div>
  )
}

export const MERCHANT_COLUMNS: Column<Merchant>[] = [
  {
    id: 'merchant',
    header: 'Merchant',
    cell: (m) => (
      <div className="tw:flex tw:min-w-48 tw:flex-col tw:gap-1">
        <SpaLink href={merchantHref(m.id)}>{merchantName(m)}</SpaLink>
        <Origin origin={m.origin} />
      </div>
    ),
  },
  {
    id: 'purchases',
    header: 'Purchases',
    className: 'num',
    cell: (m) => (
      <div className="tw:flex tw:flex-col">
        <span>{m.purchase_count}</span>
        <span className={MUTED}>{`${m.settled_count} settled`}</span>
      </div>
    ),
  },
  {
    id: 'today',
    header: 'Spent today',
    className: 'num',
    cell: (m) => money(m.spent_today_usd),
  },
  {
    id: 'month',
    header: 'Spent this month',
    className: 'num',
    cell: (m) => money(m.spent_month_usd),
  },
  {
    id: 'pending',
    header: 'Pending',
    className: 'num',
    cell: (m) => money(m.pending_usd),
  },
  { id: 'limits', header: 'Limits', cell: (m) => <Limits m={m} /> },
  {
    id: 'first-seen',
    header: 'First seen by',
    cell: (m) => <AgentName agent={m.first_seen_agent} />,
  },
]
