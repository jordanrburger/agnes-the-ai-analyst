import { AppLink } from '../../../patterns/AppLink'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { SectionCard } from '../../../patterns/SectionCard'
import { StateView } from '../../../patterns/StateView'
import {
  LARGEST_STATES,
  overviewApi,
  overviewKeys,
  type LargestPurchase,
  type SpendPeriod,
  type TopDimension,
  type TopSpend,
  type TopSpendRow,
} from '../api/overview'
import { errorText } from '../format'
import { useWalletApi } from '../shell/useWalletOverview'
import { PAYMENT_STATE_TEXT, agentLabel, money, personLabel, stateText, utcText } from '../ui'
import { filteredPurchasesHref, lastDayOf, periodText, usdUnits } from './spend'
import { pluralize } from '../../../patterns/pluralize'

const MUTED = { color: 'var(--ds-text-secondary)' }
const WARN = { color: 'var(--ds-accent-warn-ink)' }

const DIMENSIONS: { dimension: TopDimension; title: string; param: string; empty: string }[] = [
  {
    dimension: 'merchant',
    title: 'Top merchants',
    param: 'merchant',
    empty: 'No merchant was paid in this period.',
  },
  { dimension: 'person', title: 'Top people', param: 'user', empty: 'Nobody funded a purchase.' },
  { dimension: 'agent', title: 'Top agents', param: 'agent', empty: 'No agent made a purchase.' },
]

function purchasesText(count: number): string {
  return pluralize(count, 'purchase')
}

function rowIdentity(row: TopSpendRow): { id: string; label: string } | null {
  if (row.merchant)
    return {
      id: row.merchant.id,
      label: row.merchant.display_name || row.merchant.origin || row.merchant.id,
    }
  if (row.person) return { id: row.person.id, label: personLabel(row.person) }
  if (row.agent) return { id: row.agent.id, label: agentLabel(row.agent) }
  return null
}

function TopList({
  title,
  param,
  empty,
  top,
}: {
  title: string
  param: string
  empty: string
  top: TopSpend
}) {
  if (top.rows.length === 0)
    return (
      <p className="tw:m-0 tw:text-sm" style={MUTED}>
        {empty}
      </p>
    )
  const until = lastDayOf(top.until)
  return (
    <ol className="tw:m-0 tw:flex tw:flex-col tw:gap-2 tw:pl-5">
      {top.rows.map((row, i) => {
        const who = rowIdentity(row)
        return (
          <li key={who?.id ?? i}>
            <div className="tw:flex tw:flex-wrap tw:items-baseline tw:justify-between tw:gap-x-3">
              {who ? (
                <AppLink
                  href={filteredPurchasesHref([
                    [param, who.id],
                    ['since', top.since],
                    ['until', until],
                    ...LARGEST_STATES.map((state): [string, string] => ['state', state]),
                  ])}
                  aria-label={who.label}
                >
                  {who.label}
                </AppLink>
              ) : (
                <span style={MUTED}>{`Unknown ${title.toLowerCase()}`}</span>
              )}
              <strong>{money(row.settled_usd)}</strong>
            </div>
            <div className="tw:flex tw:flex-wrap tw:gap-x-3 tw:text-sm" style={MUTED}>
              <span>{purchasesText(row.purchase_count)}</span>
              <span>{`${money(row.pending_usd)} pending`}</span>
            </div>
          </li>
        )
      })}
    </ol>
  )
}

function TopCard({
  period,
  dimension,
  title,
  param,
  empty,
}: (typeof DIMENSIONS)[number] & { period: SpendPeriod }) {
  const api = useWalletApi()
  const client = useMemo(() => overviewApi(api), [api])
  const top = useQuery({
    queryKey: overviewKeys.top(period, dimension),
    queryFn: () => client.top(period, dimension),
  })
  return (
    <section aria-label={title} className="tw:flex tw:flex-col tw:gap-2">
      <h3 className="tw:m-0 tw:text-base">{title}</h3>
      {top.data ? (
        <TopList title={title} param={param} empty={empty} top={top.data} />
      ) : top.isError ? (
        <p className="tw:m-0 tw:text-sm" style={WARN}>
          {`Unknown: ${errorText(top.error)}`}
        </p>
      ) : (
        <StateView state="loading" message={`Loading ${title.toLowerCase()}…`} />
      )}
    </section>
  )
}

function byAmountDesc(a: LargestPurchase, b: LargestPurchase): number {
  const x = usdUnits(a.amount_usd) ?? 0n
  const y = usdUnits(b.amount_usd) ?? 0n
  return x === y ? 0 : x > y ? -1 : 1
}

function purchaseLabel(p: LargestPurchase): string {
  const merchant = p.merchant ? p.merchant.display_name || p.merchant.origin || p.merchant.id : null
  return merchant ?? p.purpose ?? p.id
}

function LargestPurchases({ period }: { period: SpendPeriod }) {
  const api = useWalletApi()
  const client = useMemo(() => overviewApi(api), [api])
  const largest = useQuery({
    queryKey: overviewKeys.largest(period),
    queryFn: () => client.largest(period),
  })
  const rows = useMemo(() => [...(largest.data ?? [])].sort(byAmountDesc), [largest.data])
  const allHref = filteredPurchasesHref([
    ...LARGEST_STATES.map((state): [string, string] => ['state', state]),
    ['since', period.since],
    ['until', lastDayOf(period.until)],
    ['sort', 'amount'],
    ['order', 'desc'],
  ])
  return (
    <section aria-label="Largest purchases" className="tw:flex tw:flex-col tw:gap-2">
      <h3 className="tw:m-0 tw:text-base">Largest purchases</h3>
      <p className="tw:m-0 tw:text-sm" style={MUTED}>
        Settled or pending, by purchase date
      </p>
      {largest.data ? (
        rows.length === 0 ? (
          <p className="tw:m-0 tw:text-sm" style={MUTED}>
            No purchases in this period.
          </p>
        ) : (
          <ol className="tw:m-0 tw:flex tw:flex-col tw:gap-2 tw:pl-5">
            {rows.map((p) => (
              <li key={p.id}>
                <div className="tw:flex tw:flex-wrap tw:items-baseline tw:justify-between tw:gap-x-3">
                  <AppLink href={`/wallet/purchases/${encodeURIComponent(p.id)}`}>
                    {purchaseLabel(p)}
                  </AppLink>
                  <strong>{money(p.amount_usd)}</strong>
                </div>
                <div className="tw:flex tw:flex-wrap tw:gap-x-3 tw:text-sm" style={MUTED}>
                  <span>{stateText(PAYMENT_STATE_TEXT, p.payment_state)}</span>
                  <span>{utcText(p.reserved_at) ?? p.reserved_at}</span>
                </div>
              </li>
            ))}
          </ol>
        )
      ) : largest.isError ? (
        <p className="tw:m-0 tw:text-sm" style={WARN}>
          {`Unknown: ${errorText(largest.error)}`}
        </p>
      ) : (
        <StateView state="loading" message="Loading the largest purchases…" />
      )}
      <AppLink href={allHref} className="tw:text-sm">
        View all purchases by amount
      </AppLink>
    </section>
  )
}

export function TopLists({ period }: { period: SpendPeriod }) {
  return (
    <SectionCard
      id="wallet-top"
      title="Where the money went"
      meta={<span>{`${periodText(period.since, period.until)}, by purchase date, UTC`}</span>}
    >
      <div
        className="tw:grid tw:gap-6"
        style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(14rem, 1fr))' }}
      >
        {DIMENSIONS.map((d) => (
          <TopCard key={d.dimension} period={period} {...d} />
        ))}
        <LargestPurchases period={period} />
      </div>
    </SectionCard>
  )
}
