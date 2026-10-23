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

function dollars(n: number): string {
  if (n === 0) return '$0.00'
  return n < 0.01 ? '< $0.01' : `$${n.toFixed(2)}`
}

const SETTINGS_HREF = '/admin/server-config/server'

function QueryCostReport({ cost, isAdmin }: { cost: DataAppQueryCost; isAdmin: boolean }) {
  const { summary } = cost
  const tiles: KpiTile[] = [
    {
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
    },
    {
      label: 'Queries',
      value: summary.queries,
      footnote: summary.failed > 0 ? `${summary.failed} failed` : 'None failed',
    },
    { label: 'Data scanned', value: bytesLabel(summary.bytes_scanned) },
  ]
  const people = cost.by_user.map((person) => ({
    name: person.name.split(' ')[0],
    spend: person.spend_usd,
  }))
  const ownerMode = cost.data_identity === 'owner'
  return (
    <>
      <KpiTiles label="Query cost summary" tiles={tiles} columns={3} />
      <ChartTile
        title="Spend by person"
        description={
          ownerMode
            ? 'This app reads data as its owner, so every query is counted under the owner. Switch the data identity to viewer to split by the person using the app.'
            : 'Who was using the app when the query ran.'
        }
        kind="bar"
        data={people}
        xKey="name"
        series={[{ dataKey: 'spend', name: 'Estimated spend (USD)' }]}
        valueFormatter={dollars}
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
  ) : !cost.data.enabled ? (
    <StateView
      state="empty"
      message={
        isAdmin ? (
          <>
            Query cost tracking is off on this instance.{' '}
            <AppLink href={SETTINGS_HREF}>Turn it on</AppLink> in Server settings, under Advanced
            settings, Integrations.
          </>
        ) : (
          'Query cost tracking is off on this instance. An admin can turn it on in Server settings.'
        )
      }
    />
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
