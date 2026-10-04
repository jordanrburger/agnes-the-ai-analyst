import { Badge } from '@keboola/design'
import type { ComponentProps } from 'react'
import type { Column } from '../../patterns'
import { explorerUrl, shortHash, usd, when } from './format'
import type { Allowance, FinancePurchase, Merchant, WalletNotice } from './types'

type BadgeColor = ComponentProps<typeof Badge>['color']

const STATE_COLOR: Record<string, BadgeColor> = {
  active: 'green-inverse',
  frozen: 'blue-inverse',
  settled: 'green-inverse',
  signed: 'amber-inverse',
  reserved: 'amber-inverse',
  released: 'gray-inverse',
  refused: 'red',
  promoted: 'green-inverse',
  observed: 'gray-inverse',
  blocked: 'red',
  provisioning: 'amber-inverse',
  provisioning_failed: 'red',
  failed: 'red',
  expired: 'gray-inverse',
  revoked: 'red',
}

export function StatusBadge({ value }: { value: string }) {
  return <Badge color={STATE_COLOR[value] ?? 'gray-inverse'}>{value}</Badge>
}

const MUTED = 'tw:text-muted-foreground'

function Dash() {
  return <span className={MUTED}>—</span>
}

function TxLink({ network, hash }: { network: string; hash: string }) {
  const href = explorerUrl(network, 'tx', hash)
  const label = shortHash(hash)
  if (!href) return <code title={hash}>{label}</code>
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" title={hash}>
      {label}
    </a>
  )
}

export const PURCHASE_COLUMNS: Column<FinancePurchase>[] = [
  { id: 'time', header: 'Time', cell: (p) => when(p.reserved_at) },
  { id: 'user', header: 'User', cell: (p) => p.funding_user_id },
  { id: 'agent', header: 'Agent', cell: (p) => p.agent_id },
  {
    id: 'merchant',
    header: 'Merchant',
    cell: (p) => <span title={p.url}>{p.merchant_origin ?? p.merchant_id ?? <Dash />}</span>,
  },
  { id: 'amount', header: 'Amount', className: 'num', cell: (p) => usd(p.amount_usd) },
  {
    id: 'state',
    header: 'State',
    cell: (p) => (
      <span title={p.refusal ?? undefined}>
        <StatusBadge value={p.state} />
      </span>
    ),
  },
  {
    id: 'tx',
    header: 'Transaction',
    cell: (p) => (p.tx_hash ? <TxLink network={p.network} hash={p.tx_hash} /> : <Dash />),
  },
  {
    id: 'response',
    header: 'Response',
    cell: (p) => (p.response_status === null ? <Dash /> : String(p.response_status)),
  },
]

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

export const ALLOWANCE_COLUMNS: Column<Allowance>[] = [
  {
    id: 'user',
    header: 'User',
    cell: (a) => (
      <div className="tw:flex tw:flex-col">
        <span>{a.email ?? a.user_id}</span>
        {a.name && <span className={MUTED}>{a.name}</span>}
      </div>
    ),
  },
  { id: 'daily', header: 'Daily limit', className: 'num', cell: (a) => usd(a.daily_usd) },
  { id: 'monthly', header: 'Monthly limit', className: 'num', cell: (a) => usd(a.monthly_usd) },
  {
    id: 'frozen',
    header: 'Frozen',
    cell: (a) => (a.frozen ? <StatusBadge value="frozen" /> : <span className={MUTED}>No</span>),
  },
  { id: 'set_by', header: 'Set by', cell: (a) => a.set_by },
  { id: 'updated', header: 'Updated', cell: (a) => when(a.updated_at) },
]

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

export function matchesMerchant(m: Merchant, term: string): boolean {
  const q = term.trim().toLowerCase()
  if (!q) return true
  return [m.display_name, m.origin, m.pay_to, m.id].some((v) => (v ?? '').toLowerCase().includes(q))
}

export function matchesAllowance(a: Allowance, term: string): boolean {
  const q = term.trim().toLowerCase()
  return !q || [a.email, a.name, a.user_id].some((v) => (v ?? '').toLowerCase().includes(q))
}
