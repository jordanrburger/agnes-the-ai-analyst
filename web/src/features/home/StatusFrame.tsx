import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { KpiTiles, StateView, Timestamp } from '../../patterns'
import type { HomeApi, HomeStats, StatsWindow } from './api'
import { Segmented } from '../../patterns/Segmented'
import { formatNumber } from '../../patterns/numberFormat'

function projectsFootnote({ sessions, projects_covered }: HomeStats): string {
  if (sessions === 0 || projects_covered >= sessions) return 'distinct folders'
  const share = Math.floor((100 * projects_covered) / sessions)
  return `distinct folders, from ${share === 0 && projects_covered > 0 ? 'under 1' : share}% of sessions`
}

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
        <Segmented
          type="single"
          size="small"
          aria-label="Time window"
          value={range}
          onValueChange={(value: string) => value && setRange(value as StatsWindow)}
        >
          <Segmented.Item value="24h">24h</Segmented.Item>
          <Segmented.Item value="7d">7d</Segmented.Item>
        </Segmented>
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
            {
              label: 'Sessions',
              value: formatNumber(stats.data.sessions, { compact: true, digits: 1 }),
              footnote: span,
            },
            {
              label: 'Prompts',
              value: formatNumber(stats.data.prompts, { compact: true, digits: 1 }),
              footnote: 'user messages',
            },
            {
              label: 'Tokens',
              value: formatNumber(stats.data.tokens.total, { compact: true, digits: 1 }),
              footnote: 'in + out + cache',
            },
            {
              label: 'Projects',
              value: formatNumber(stats.data.projects, { compact: true, digits: 1 }),
              footnote: projectsFootnote(stats.data),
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
