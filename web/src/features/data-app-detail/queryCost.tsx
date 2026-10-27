import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import {
  AppLink,
  ChartTile,
  KpiTiles,
  StateView,
  TimeRange,
  type KpiTile,
  type TimeRangeOption,
} from '../../patterns'
import { dataAppDetailApi } from './api'
import { QUERY_COST_QUERY_KEY } from './keys'
import type { DataAppDetail, DataAppQueryCost, QueryCostPeriod } from './types'

const PERIODS: readonly TimeRangeOption<QueryCostPeriod>[] = [
  { value: 'today', label: 'Today' },
  { value: 'yesterday', label: 'Yesterday' },
  { value: 'last_7_days', label: 'Last 7 days' },
  { value: 'last_30_days', label: 'Last 30 days' },
  { value: 'last_90_days', label: 'Last 90 days' },
]

const UNITS = ['B', 'KiB', 'MiB', 'GiB', 'TiB'] as const

function bytesLabel(n: number): string {
  let value = n
  let unit = 0
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${unit === 0 ? value : value.toFixed(value >= 100 ? 0 : 1)} ${UNITS[unit]}`
}

function durationLabel(ms: number): string {
  const seconds = ms / 1000
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 1 : 0)} s`
  if (seconds < 3600) return `${(seconds / 60).toFixed(1)} min`
  return `${(seconds / 3600).toFixed(1)} h`
}

function dollars(n: number): string {
  if (n === 0) return '$0.00'
  return n < 0.01 ? '< $0.01' : `$${n.toFixed(2)}`
}

const SETTINGS_HREF = '/admin/server-config/server'

function QueryCostReport({ cost, isAdmin }: { cost: DataAppQueryCost; isAdmin: boolean }) {
  const { summary } = cost
  const billed = summary.bytes_billed > 0
  const tiles: KpiTile[] = [
    {
      label: 'Query time',
      value: durationLabel(summary.duration_ms),
      footnote: 'Total time the queries ran',
    },
    {
      label: 'Queries',
      value: summary.queries,
      footnote: summary.failed > 0 ? `${summary.failed} failed` : 'None failed',
    },
    { label: 'Data scanned', value: bytesLabel(summary.bytes_scanned) },
  ]
  if (billed) {
    tiles.push({
      label: 'Estimated spend',
      value: dollars(summary.spend_usd),
      footnote: (
        <>
          {bytesLabel(summary.bytes_billed)} billed at ${cost.usd_per_tib} per TiB
          {isAdmin && (
            <>
              {' '}
              <AppLink href={SETTINGS_HREF}>Change the price per TiB</AppLink>
            </>
          )}
        </>
      ),
    })
  }
  const people = cost.by_user.map((person) => ({
    name: person.name.split(' ')[0],
    value: billed ? person.spend_usd : Math.round(person.duration_ms / 1000),
  }))
  const ownerMode = cost.data_identity === 'owner'
  const title = billed ? 'Spend by person' : 'Query time by person'
  return (
    <>
      <KpiTiles label="Query cost summary" tiles={tiles} columns={billed ? 4 : 3} />
      <ChartTile
        title={title}
        label={`${title}: ${PERIODS.find((option) => option.value === cost.period)?.label ?? cost.period}`}
        description={
          ownerMode
            ? 'This app reads data as its owner, so its queries are counted under the owner. Queries from before it was switched may still show the people who ran them. Switch the data identity to viewer to split by the person using the app.'
            : 'Who was using the app when the query ran.'
        }
        kind="bar"
        data={people}
        xKey="name"
        series={[
          { dataKey: 'value', name: billed ? 'Estimated spend (USD)' : 'Query time (seconds)' },
        ]}
        valueFormatter={billed ? dollars : (n) => durationLabel(n * 1000)}
        height={200}
        empty="No queries in this period."
      />
    </>
  )
}

export function QueryCostSection({
  api,
  app,
  isAdmin,
}: {
  api: ApiClient
  app: DataAppDetail
  isAdmin: boolean
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const [period, setPeriod] = useState<QueryCostPeriod>('last_7_days')
  const cost = useQuery({
    queryKey: QUERY_COST_QUERY_KEY(app.slug, period),
    queryFn: () => client.queryCost(app.slug, period),
    retry: false,
  })

  const report = cost.isPending ? (
    <StateView state="loading" message="Loading query cost…" />
  ) : cost.isError ? (
    <StateView state="failed" message={humanError(cost.error)} />
  ) : (
    <QueryCostReport cost={cost.data} isAdmin={isAdmin} />
  )

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <TimeRange label="Query cost period" value={period} options={PERIODS} onChange={setPeriod} />
      {report}
    </div>
  )
}
