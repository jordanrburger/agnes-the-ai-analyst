import { Badge, ButtonInline } from '@keboola/design'
import { useState, type ComponentProps, type ReactNode } from 'react'
import type { Column } from '../../../patterns'
import type { FinancePurchase, PaymentState, PurchaseOrder, PurchaseSort } from '../api/purchases'
import { explorerUrl, shortHash } from '../format'
import { Dash } from '../shell/StatusBadge'
import {
  AgentName,
  DELIVERY_OUTCOME_TEXT,
  PAYMENT_STATE_TEXT,
  PersonName,
  money,
  stateText,
  utcText,
} from '../ui'
import { SpaLink } from './SpaLink'

export const PURPOSE_PREVIEW_CHARS = 80

type BadgeColor = ComponentProps<typeof Badge>['color']

const PAYMENT_STATE_COLOR: Record<PaymentState, BadgeColor> = {
  reserved: 'amber-inverse',
  signed: 'amber-inverse',
  settled: 'green-inverse',
  released: 'gray-inverse',
  refused: 'red',
}

export function purchaseHref(id: string): string {
  return `/wallet/purchases/${encodeURIComponent(id)}`
}

export function merchantHref(origin: string): string {
  return `/wallet/merchants?${new URLSearchParams({ q: origin }).toString()}`
}

function Purpose({ text }: { text: string | null }) {
  const [open, setOpen] = useState(false)
  if (!text) return <Dash />
  if (text.length <= PURPOSE_PREVIEW_CHARS) return <span>{text}</span>
  return (
    <span className="tw:inline-flex tw:flex-col tw:items-start tw:gap-1">
      <span>{open ? text : `${text.slice(0, PURPOSE_PREVIEW_CHARS).trimEnd()}…`}</span>
      <ButtonInline type="button" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        {open ? 'Show less' : 'Show full purpose'}
      </ButtonInline>
    </span>
  )
}

function Merchant({ purchase }: { purchase: FinancePurchase }) {
  const merchant = purchase.merchant
  if (!merchant) return <Dash />
  const label = merchant.display_name || merchant.origin || merchant.id
  if (!merchant.origin) return <span>{label}</span>
  return (
    <SpaLink href={merchantHref(merchant.origin)} title={merchant.origin}>
      {label}
    </SpaLink>
  )
}

function Settlement({ purchase }: { purchase: FinancePurchase }) {
  if (!purchase.tx_hash) return <Dash />
  const href = explorerUrl(purchase.network, 'tx', purchase.tx_hash)
  const label = shortHash(purchase.tx_hash)
  if (!href) return <code title={purchase.tx_hash}>{label}</code>
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" title={purchase.tx_hash}>
      {label}
    </a>
  )
}

export interface SortState {
  sort: PurchaseSort
  order: PurchaseOrder
  onSort: (sort: PurchaseSort) => void
}

const SORT_NOUN: Record<PurchaseSort, string> = { reserved_at: 'date', amount: 'amount' }

export function nextOrder(sort: PurchaseSort, state: SortState): PurchaseOrder {
  if (state.sort !== sort) return 'desc'
  return state.order === 'desc' ? 'asc' : 'desc'
}

function SortHeader({
  sort,
  label,
  state,
}: {
  sort: PurchaseSort
  label: string
  state: SortState
}): ReactNode {
  const active = state.sort === sort
  const name = active
    ? `Sort by ${SORT_NOUN[sort]}, ${nextOrder(sort, state) === 'asc' ? 'ascending' : 'descending'}`
    : `Sort by ${SORT_NOUN[sort]}`
  return (
    <ButtonInline type="button" color="dark" aria-label={name} onClick={() => state.onSort(sort)}>
      {label}
      {active && <span aria-hidden="true">{state.order === 'desc' ? ' ↓' : ' ↑'}</span>}
    </ButtonInline>
  )
}

export function purchaseColumns(sort: SortState): Column<FinancePurchase>[] {
  return [
    {
      id: 'date',
      header: <SortHeader sort="reserved_at" label="Date (UTC)" state={sort} />,
      cell: (p) => (
        <SpaLink href={purchaseHref(p.id)}>{utcText(p.reserved_at) ?? p.reserved_at}</SpaLink>
      ),
    },
    {
      id: 'user',
      header: 'Funding User',
      cell: (p) => <PersonName person={p.funding_user} />,
    },
    { id: 'agent', header: 'Agent', cell: (p) => <AgentName agent={p.agent} /> },
    { id: 'merchant', header: 'Merchant', cell: (p) => <Merchant purchase={p} /> },
    { id: 'purpose', header: 'Purpose', cell: (p) => <Purpose text={p.purpose} /> },
    {
      id: 'amount',
      header: <SortHeader sort="amount" label="Amount" state={sort} />,
      className: 'num',
      cell: (p) => money(p.amount_usd),
    },
    {
      id: 'payment_state',
      header: 'Payment state',
      cell: (p) => (
        <Badge color={PAYMENT_STATE_COLOR[p.payment_state] ?? 'gray-inverse'}>
          {stateText(PAYMENT_STATE_TEXT, p.payment_state)}
        </Badge>
      ),
    },
    {
      id: 'delivery_outcome',
      header: 'Delivery outcome',
      cell: (p) => stateText(DELIVERY_OUTCOME_TEXT, p.delivery_outcome),
    },
    { id: 'settlement', header: 'Settlement', cell: (p) => <Settlement purchase={p} /> },
  ]
}
