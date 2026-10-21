import { ToggleGroup } from '@keboola/design'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { KpiTiles, StateView, Timestamp } from '../../patterns'
import type { HomeApi, StatsWindow } from './api'

const NUMBER = new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 })

export function StatusFrame({ client }: { client: HomeApi }) {
  const [range, setRange] = useState<StatsWindow>('24h')
  const stats = useQuery({
    queryKey: ['home', 'stats', range],
    queryFn: () => client.stats(range),
    placeholderData: keepPreviousData,
  })
  const span = range === '24h' ? 'last 24 hours' : 'last 7 days'

  return (
    <section className="tw:flex tw:flex-col tw:gap-3" aria-labelledby="home-status-title">
      <div className="tw:flex tw:items-center tw:justify-between tw:gap-3">
        <h2 id="home-status-title" className="tw:m-0 tw:text-lg tw:font-semibold">
          Status
        </h2>
        <ToggleGroup
          type="single"
          size="small"
          aria-label="Time window"
          value={range}
          onValueChange={(value: string) => value && setRange(value as StatsWindow)}
        >
          <ToggleGroup.Item value="24h">24h</ToggleGroup.Item>
          <ToggleGroup.Item value="7d">7d</ToggleGroup.Item>
        </ToggleGroup>
      </div>
      {stats.data ? (
        <KpiTiles
          label="Your activity"
          tiles={[
            {
              label: 'Last sync',
              value: <Timestamp value={stats.data.last_pull_at} empty="Never" />,
              footnote: 'your last agnes pull',
            },
            { label: 'Sessions', value: NUMBER.format(stats.data.sessions), footnote: span },
            {
              label: 'Prompts',
              value: NUMBER.format(stats.data.prompts),
              footnote: 'user messages',
            },
            {
              label: 'Tokens',
              value: NUMBER.format(stats.data.tokens.total),
              footnote: 'in + out + cache',
            },
            {
              label: 'Projects',
              value: NUMBER.format(stats.data.projects),
              footnote: 'distinct folders',
            },
          ]}
        />
      ) : stats.isError ? (
        <StateView
          state="failed"
          message="Couldn't load your activity. Reload the page to try again."
        />
      ) : (
        <StateView state="loading" message="Loading your activity…" />
      )}
    </section>
  )
}
