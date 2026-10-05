import { Badge } from '@keboola/design'
import { ExternalLink } from '@keboola/design/icons'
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

function MerchantCell({ m }: { m: Merchant }) {
  const name = merchantName(m)
  const href = safeOriginHref(m.origin)
  return (
    <div className="tw:flex tw:min-w-48 tw:flex-col tw:gap-0.5">
      <span className="tw:inline-flex tw:items-center tw:gap-1">
        <SpaLink href={merchantHref(m.id)} className="tw:font-semibold">
          {name}
        </SpaLink>
        {href && (
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            aria-label={`Open ${m.origin} in a new tab`}
            title={`Open ${m.origin} in a new tab`}
            className={`${MUTED} tw:inline-flex`}
          >
            <ExternalLink aria-hidden size={13} />
          </a>
        )}
      </span>
      {m.origin && name !== m.origin && (
        <span className={`${MUTED} tw:text-sm tw:break-all`}>{m.origin}</span>
      )}
    </div>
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
    cell: (m) => <MerchantCell m={m} />,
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
