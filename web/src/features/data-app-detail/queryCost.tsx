import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import {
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
import { formatBytes, formatNumber } from '../../patterns/numberFormat'

const PERIODS: readonly TimeRangeOption<QueryCostPeriod>[] = [
  { value: 'today', label: 'Today' },
  { value: 'yesterday', label: 'Yesterday' },
  { value: 'last_7_days', label: 'Last 7 days' },
  { value: 'last_30_days', label: 'Last 30 days' },
  { value: 'last_90_days', label: 'Last 90 days' },
]

function durationLabel(ms: number): string {
  if (ms > 0 && ms < 50) return `${Math.round(ms)} ms`
  const seconds = ms / 1000
  if (seconds < 60)
    return `${formatNumber(seconds, { digits: seconds < 10 ? 1 : 0, fixed: true })} s`
  if (seconds < 3600) return `${formatNumber(seconds / 60, { digits: 1, fixed: true })} min`
  return `${formatNumber(seconds / 3600, { digits: 1, fixed: true })} h`
}

function QueryCostReport({ cost }: { cost: DataAppQueryCost }) {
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
    { label: 'Data scanned', value: formatBytes(summary.bytes_scanned) },
  ]
  if (billed) {
    tiles.push({
      label: 'Data billed',
      value: formatBytes(summary.bytes_billed),
      footnote: 'What the source charged for',
    })
  }
  const people = cost.by_user.map((person) => ({
    name: person.name.split(' ')[0],
    value: person.duration_ms / 1000,
  }))
  const ownerMode = cost.data_identity === 'owner'
  const title = 'Query time by person'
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
        series={[{ dataKey: 'value', name: 'Query time (seconds)' }]}
        valueFormatter={(n) => durationLabel(n * 1000)}
        height={200}
        empty="No queries in this period."
      />
    </>
  )
}

export function QueryCostSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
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
    <QueryCostReport cost={cost.data} />
  )

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <TimeRange label="Query cost period" value={period} options={PERIODS} onChange={setPeriod} />
      {report}
    </div>
  )
}
