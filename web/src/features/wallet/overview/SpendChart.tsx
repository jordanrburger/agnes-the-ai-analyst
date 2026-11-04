import { useQuery } from '@tanstack/react-query'
import { Table } from '@keboola/design'
import { useId, useMemo, useState } from 'react'
import { SectionCard } from '../../../patterns/SectionCard'
import {
  overviewApi,
  overviewKeys,
  type SpendPeriod,
  type SpendTrend,
  type TrendBasis,
} from '../api/overview'
import { errorText } from '../format'
import { useWalletApi } from '../shell/useWalletOverview'
import { AsOf, money } from '../ui'
import { changeText, lastDayOf, periodText, usdUnits } from './spend'
import { StateView } from '../../../patterns/StateView'
import { Segmented } from '../../../patterns/Segmented'
import { pluralize } from '../../../patterns/pluralize'

type SpendDay = SpendTrend['days'][number]

const BASIS_OPTIONS: { value: TrendBasis; label: string; text: string }[] = [
  {
    value: 'reservation',
    label: 'Purchase date',
    text: 'By purchase date (reservation), UTC. The basis of allowance and mandate usage.',
  },
  {
    value: 'chain',
    label: 'Chain date',
    text: 'By chain date (block time), UTC. Settled spend only; pending purchases have no chain date.',
  },
]

const CHART_HEIGHT = 120
const BAR_WIDTH = 10
const BAR_GAP = 4
const NOT_ON_CHAIN = 'Not counted by chain date'

const SETTLED_FILL = 'var(--ds-primary)'
const PENDING_FILL = 'var(--ds-accent-warn-line)'
const MUTED = { color: 'var(--ds-text-secondary)' }

function units(usd: string | null): bigint {
  return usdUnits(usd) ?? 0n
}

function scaled(value: bigint, max: bigint): number {
  return max === 0n ? 0 : Number((value * BigInt(CHART_HEIGHT)) / max)
}

function settlementsText(count: number): string {
  return pluralize(count, 'settlement')
}

function chartSummary(trend: SpendTrend, peak: SpendDay | null): string {
  const period = periodText(trend.since, trend.until)
  const peakText =
    peak && units(peak.settled_usd) > 0n
      ? ` Highest settled day ${peak.day} with ${money(peak.settled_usd)}.`
      : ' No settled spend in the period.'
  return `Settled ${money(trend.total_usd)} from ${period}.${peakText}`
}

export interface SpendChartProps {
  days: SpendDay[]
  basis: TrendBasis
  summary: string
}

export function SpendChart({ days, basis, summary }: SpendChartProps) {
  const titleId = useId()
  const descId = useId()
  const totals = days.map(
    (d) => units(d.settled_usd) + (basis === 'chain' ? 0n : units(d.pending_usd)),
  )
  const max = totals.reduce((a, b) => (b > a ? b : a), 0n)
  const width = Math.max(days.length, 1) * (BAR_WIDTH + BAR_GAP)
  return (
    <svg
      role="img"
      aria-labelledby={`${titleId} ${descId}`}
      viewBox={`0 0 ${width} ${CHART_HEIGHT + 1}`}
      preserveAspectRatio="none"
      className="tw:block tw:h-32 tw:w-full"
    >
      <title id={titleId}>Daily spend</title>
      <desc id={descId}>{summary}</desc>
      {days.map((d, i) => {
        const settled = scaled(units(d.settled_usd), max)
        const pending = basis === 'chain' ? 0 : scaled(units(d.pending_usd), max)
        const x = i * (BAR_WIDTH + BAR_GAP)
        const label =
          basis === 'chain'
            ? `${d.day}: settled ${money(d.settled_usd)}`
            : `${d.day}: settled ${money(d.settled_usd)}, pending ${money(d.pending_usd)}`
        return (
          <g key={d.day}>
            <title>{label}</title>
            <rect
              x={x}
              y={CHART_HEIGHT - settled}
              width={BAR_WIDTH}
              height={settled}
              fill={SETTLED_FILL}
            />
            <rect
              x={x}
              y={CHART_HEIGHT - settled - pending}
              width={BAR_WIDTH}
              height={pending}
              fill={PENDING_FILL}
            />
          </g>
        )
      })}
      <line
        x1={0}
        x2={width}
        y1={CHART_HEIGHT}
        y2={CHART_HEIGHT}
        stroke="var(--ds-border)"
        strokeWidth={1}
      />
    </svg>
  )
}

function Legend({ basis }: { basis: TrendBasis }) {
  const swatch = (fill: string) => (
    <span
      aria-hidden="true"
      className="tw:inline-block tw:size-3 tw:rounded-sm"
      style={{ background: fill }}
    />
  )
  return (
    <div className="tw:flex tw:flex-wrap tw:gap-4 tw:text-sm" style={MUTED}>
      <span className="tw:inline-flex tw:items-center tw:gap-1">
        {swatch(SETTLED_FILL)}
        Settled
      </span>
      {basis === 'reservation' && (
        <span className="tw:inline-flex tw:items-center tw:gap-1">
          {swatch(PENDING_FILL)}
          Pending
        </span>
      )}
    </div>
  )
}

function DayTable({ trend }: { trend: SpendTrend }) {
  return (
    <details className="tw:text-sm">
      <summary>Show the figures as a table</summary>
      <Table aria-label={`Daily spend, ${periodText(trend.since, trend.until)} (UTC)`}>
        <Table.Header>
          <Table.Row>
            <Table.Head>Day</Table.Head>
            <Table.Head className="num">Settled</Table.Head>
            <Table.Head className="num">Pending</Table.Head>
          </Table.Row>
        </Table.Header>
        <Table.Body>
          {trend.days.map((d) => (
            <Table.Row key={d.day}>
              <Table.Cell>{d.day}</Table.Cell>
              <Table.Cell className="num">{money(d.settled_usd)}</Table.Cell>
              <Table.Cell className="num">
                {d.pending_usd === null ? NOT_ON_CHAIN : money(d.pending_usd)}
              </Table.Cell>
            </Table.Row>
          ))}
        </Table.Body>
      </Table>
    </details>
  )
}

function Comparison({ trend }: { trend: SpendTrend }) {
  return (
    <dl
      className="tw:m-0 tw:grid tw:gap-y-1"
      style={{ columnGap: '1.5rem', gridTemplateColumns: 'repeat(auto-fit, minmax(12rem, 1fr))' }}
    >
      <div>
        <dt style={MUTED}>{`Settled, ${periodText(trend.since, trend.until)}`}</dt>
        <dd className="tw:m-0 tw:text-xl">
          <strong>{money(trend.total_usd)}</strong>
        </dd>
      </div>
      <div>
        <dt style={MUTED}>Pending in the period</dt>
        <dd className="tw:m-0">
          {trend.pending_total_usd === null ? NOT_ON_CHAIN : money(trend.pending_total_usd)}
        </dd>
      </div>
      <div>
        <dt
          style={MUTED}
        >{`Previous period, ${periodText(trend.previous_since, trend.previous_until)}`}</dt>
        <dd className="tw:m-0">{money(trend.previous_total_usd)}</dd>
      </div>
      <div>
        <dt style={MUTED}>
          {trend.current_period_complete
            ? 'Change vs previous period'
            : 'Change so far vs previous period'}
        </dt>
        <dd
          className="tw:m-0"
          style={trend.change_pct === null ? { color: 'var(--ds-accent-warn-ink)' } : undefined}
        >
          {changeText(trend.change_pct)}
        </dd>
      </div>
    </dl>
  )
}

function BasisToggle({
  basis,
  onChange,
}: {
  basis: TrendBasis
  onChange: (basis: TrendBasis) => void
}) {
  return (
    <Segmented
      type="single"
      value={basis}
      onValueChange={(value) => {
        const next = BASIS_OPTIONS.find((o) => o.value === value)
        if (next && next.value !== basis) onChange(next.value)
      }}
      aria-label="Date basis"
    >
      {BASIS_OPTIONS.map((option) => (
        <Segmented.Item key={option.value} value={option.value}>
          {option.label}
        </Segmented.Item>
      ))}
    </Segmented>
  )
}

function TrendBody({ trend }: { trend: SpendTrend }) {
  const basisText = BASIS_OPTIONS.find((o) => o.value === trend.basis)?.text ?? ''
  const peak = trend.days.reduce<SpendDay | null>(
    (best, d) => (best === null || units(d.settled_usd) > units(best.settled_usd) ? d : best),
    null,
  )
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <p className="tw:m-0 tw:text-sm" style={MUTED}>
        {basisText}
        {trend.recorded_basis_entries !== null && trend.recorded_basis_entries > 0 && (
          <span>{` ${settlementsText(trend.recorded_basis_entries)} dated by recording time because no block time was stored.`}</span>
        )}
        {trend.reconciled_through_block !== null && (
          <span>{` Reconciled through block ${trend.reconciled_through_block}, checked ${trend.scan_checked_at ?? 'never'}; later days may be incomplete.`}</span>
        )}
      </p>
      <Comparison trend={trend} />
      <SpendChart days={trend.days} basis={trend.basis} summary={chartSummary(trend, peak)} />
      <div className="tw:flex tw:justify-between tw:text-xs" style={MUTED} aria-hidden="true">
        <span>{trend.since}</span>
        <span>{lastDayOf(trend.until)}</span>
      </div>
      <Legend basis={trend.basis} />
      <DayTable trend={trend} />
    </div>
  )
}

export function SpendTrendSection({ period }: { period: SpendPeriod }) {
  const api = useWalletApi()
  const client = useMemo(() => overviewApi(api), [api])
  const [basis, setBasis] = useState<TrendBasis>('reservation')
  const trend = useQuery({
    queryKey: overviewKeys.trend(period, basis),
    queryFn: () => client.trend(period, basis),
  })
  return (
    <SectionCard
      id="wallet-trend"
      title="Daily spend"
      meta={trend.data ? <AsOf at={trend.data.as_of} timezone={trend.data.timezone} /> : undefined}
    >
      <section aria-label="Daily spend" className="tw:flex tw:flex-col tw:gap-3">
        <BasisToggle basis={basis} onChange={setBasis} />
        {trend.data ? (
          <TrendBody trend={trend.data} />
        ) : trend.isError ? (
          <p className="tw:m-0" style={{ color: 'var(--ds-accent-warn-ink)' }}>
            {`Spend trend unknown: ${errorText(trend.error)}`}
          </p>
        ) : (
          <StateView state="loading" message="Loading the spend trend…" />
        )}
      </section>
    </SectionCard>
  )
}
