import type { Column } from '../../../patterns'
import type { Merchant } from '../api/merchants'
import { usd } from '../format'
import { Dash, MUTED, StatusBadge } from '../shell/StatusBadge'

function hasSpend(rows: Merchant[] | undefined): boolean {
  return (rows ?? []).some(
    (m) =>
      m.spent_today_usd !== undefined ||
      m.spent_month_usd !== undefined ||
      m.outstanding_usd !== undefined,
  )
}

export function merchantColumns(rows: Merchant[] | undefined): Column<Merchant>[] {
  const spend: Column<Merchant>[] = hasSpend(rows)
    ? [
        {
          id: 'today',
          header: 'Spent today',
          className: 'num',
          cell: (m) => usd(m.spent_today_usd),
        },
        {
          id: 'month',
          header: 'Spent this month',
          className: 'num',
          cell: (m) => usd(m.spent_month_usd),
        },
        {
          id: 'outstanding',
          header: 'Outstanding',
          className: 'num',
          cell: (m) => usd(m.outstanding_usd),
        },
      ]
    : []
  return [
    {
      id: 'merchant',
      header: 'Merchant',
      cell: (m) => (
        <div className="tw:flex tw:flex-col">
          <span>{m.display_name || m.origin}</span>
          {m.display_name && <span className={MUTED}>{m.origin}</span>}
        </div>
      ),
    },
    {
      id: 'status',
      header: 'Status',
      cell: (m) => (
        <div className="tw:flex tw:flex-col tw:gap-1">
          <StatusBadge value={m.status} />
          {m.status_reason && <span className={MUTED}>{m.status_reason}</span>}
        </div>
      ),
    },
    ...spend,
    {
      id: 'limits',
      header: 'Daily / monthly ceiling',
      cell: (m) =>
        m.daily_usd || m.monthly_usd ? `${usd(m.daily_usd)} / ${usd(m.monthly_usd)}` : <Dash />,
    },
    {
      id: 'published',
      header: 'Published max',
      className: 'num',
      cell: (m) => usd(m.published_max_usd),
    },
    { id: 'network', header: 'Network', cell: (m) => m.network },
  ]
}

export function matchesMerchant(m: Merchant, term: string): boolean {
  const q = term.trim().toLowerCase()
  if (!q) return true
  return [m.display_name, m.origin, m.pay_to, m.id].some((v) => (v ?? '').toLowerCase().includes(q))
}
