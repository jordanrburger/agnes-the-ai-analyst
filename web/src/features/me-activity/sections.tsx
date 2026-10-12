import {
  Chart,
  FactList,
  KpiTiles,
  StateView,
  type DetailSection,
  type KpiTile,
} from '../../patterns'
import type { ActivityLeaderboard, ActivityStrip, ActivitySummary } from './api'

const number = new Intl.NumberFormat()

function stripTiles(strip: ActivityStrip, days: number): KpiTile[] {
  return [
    {
      label: 'Active days',
      value: number.format(strip.active_days),
      footnote: `Out of the last ${days} days`,
    },
    { label: 'Sessions', value: number.format(strip.sessions), footnote: strip.range_label },
    {
      label: 'Prompts',
      value: number.format(strip.prompts.total),
      footnote:
        strip.prompts.per_session == null ? undefined : `${strip.prompts.per_session} per session`,
    },
    {
      label: 'Tools explored',
      value: number.format(strip.tools_explored),
      footnote:
        strip.tools_per_session == null ? undefined : `${strip.tools_per_session} per session`,
    },
  ]
}

function dailyChart(strip: ActivityStrip, metric: 'sessions' | 'prompts', name: string) {
  const active = strip.daily.some((day) => day[metric] > 0)
  return (
    <Chart
      kind="bar"
      data={strip.daily_available && active ? strip.daily : []}
      xKey="label"
      series={[{ dataKey: metric, name, color: metric === 'sessions' ? 1 : 2 }]}
      empty={
        strip.daily_available
          ? `No ${name.toLowerCase()} on any day of this period.`
          : 'No daily breakdown for this period yet.'
      }
    />
  )
}

function countFacts(rows: ActivityStrip['top_tools']) {
  return rows.map((row) => ({ label: row.name, value: number.format(row.count) }))
}

function leaderboardSections(board: ActivityLeaderboard): DetailSection[] {
  if (board.state === 'unavailable')
    return [
      {
        id: 'leaderboard',
        title: 'Leaderboard',
        body: <StateView state="failed" message="The leaderboard is unavailable right now." />,
      },
    ]
  const people: DetailSection = {
    id: 'leaderboard',
    title: 'Leaderboard',
    body:
      board.rows.length === 0 ? (
        <FactList facts={[{ label: 'Nobody yet', value: 'No sessions in this period.' }]} />
      ) : (
        <FactList
          facts={board.rows.map((row) => ({
            key: `rank-${row.rank}-${row.display_name}`,
            label: `#${row.rank} ${row.display_name}${row.is_me ? ' (you)' : ''}`,
            value: `${row.active_days} active days · ${row.sessions} sessions · ${row.team_label}`,
          }))}
        />
      ),
  }
  if (board.teams.length === 0) return [people]
  return [
    people,
    {
      id: 'teams',
      title: 'Teams',
      body: (
        <FactList
          facts={board.teams.map((team) => ({
            key: team.name,
            label: team.display_name,
            value: `${team.avg_active_days} avg active days · ${team.active_members} of ${team.members} active (${team.participation_pct}%)`,
          }))}
        />
      ),
    },
  ]
}

export function activitySections(summary: ActivitySummary): DetailSection[] {
  const { strip } = summary
  const sections: DetailSection[] = [
    {
      id: 'overview',
      title: 'Your period',
      frame: false,
      body: <KpiTiles label="Your activity" tiles={stripTiles(strip, summary.days)} />,
    },
    {
      id: 'rhythm',
      title: 'Sessions per day',
      meta: strip.range_label,
      body: dailyChart(strip, 'sessions', 'Sessions'),
    },
    {
      id: 'prompts',
      title: 'Prompts per day',
      meta: strip.range_label,
      body: dailyChart(strip, 'prompts', 'Prompts'),
    },
  ]
  if (strip.top_tools.length > 0)
    sections.push({
      id: 'tools',
      title: 'Tools you reach for',
      body: <FactList facts={countFacts(strip.top_tools)} />,
    })
  if (strip.top_resources.length > 0)
    sections.push({
      id: 'resources',
      title: 'Data you read',
      footer: strip.resources_sampled ? 'Counted from your newest queries only.' : undefined,
      body: <FactList facts={countFacts(strip.top_resources)} />,
    })
  return summary.leaderboard ? [...sections, ...leaderboardSections(summary.leaderboard)] : sections
}
