import { Avatar } from '@keboola/design'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  Chart,
  IndexBody,
  KpiTiles,
  ListSearch,
  StateView,
  type Column,
  type DetailSection,
  type KpiTile,
} from '../../patterns'
import { formatRelative } from '../admin-users/format'
import {
  adoptionApi,
  type AdoptionDay,
  type AdoptionKpis,
  type AdoptionSkillRow,
  type AdoptionUserRow,
  type AdoptionWindow,
} from './api'

const SEARCH_DELAY_MS = 250
const PEOPLE = { one: 'person', other: 'people' }
const dayLabel = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: 'numeric',
  timeZone: 'UTC',
})

export function formatCount(value: number): string {
  if (value >= 1e6) return `${(value / 1e6).toFixed(1)}M`
  if (value >= 1e4) return `${Math.round(value / 1e3)}k`
  if (value >= 1e3) return `${(value / 1e3).toFixed(1)}k`
  return String(value)
}

export function formatUsd(value: number | null): string {
  if (value == null) return '—'
  if (value === 0) return '$0.00'
  if (value < 0.01) return '<$0.01'
  return `$${value.toFixed(2)}`
}

function useDebounced(value: string, delay: number): string {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])
  return debounced
}

function kpiTiles(kpis: AdoptionKpis): KpiTile[] {
  return [
    { label: 'Active users', value: formatCount(kpis.active_users), footnote: 'distinct people' },
    {
      label: 'Time spent',
      value: `${kpis.active_hours}h`,
      footnote: `${kpis.wall_hours}h wall-clock`,
    },
    { label: 'Sessions', value: formatCount(kpis.sessions), footnote: 'Claude Code' },
    {
      label: 'Skill usage',
      value: formatCount(kpis.skill_invocations),
      footnote: `${kpis.distinct_skills} distinct skills`,
    },
    { label: 'Tokens', value: formatCount(kpis.tokens), footnote: 'in + out + cache' },
    { label: 'Cost', value: formatUsd(kpis.cost_usd), footnote: 'those tokens, priced' },
    { label: 'Prompts', value: formatCount(kpis.prompts), footnote: 'user messages' },
  ]
}

type TrendMetric = Exclude<keyof AdoptionDay, 'day' | 'wall_hours'>

const TRENDS: { metric: TrendMetric; title: string; name: string }[] = [
  { metric: 'active_users', title: 'Active users / day', name: 'Active users' },
  { metric: 'active_hours', title: 'Active hours / day', name: 'Active hours' },
  { metric: 'sessions', title: 'Sessions / day', name: 'Sessions' },
  { metric: 'skill_invocations', title: 'Skill invocations / day', name: 'Skill invocations' },
  { metric: 'prompts', title: 'Prompts / day', name: 'Prompts' },
  { metric: 'tokens', title: 'Tokens / day', name: 'Tokens' },
]

function TrendChart({ api, metric, name }: { api: ApiClient; metric: TrendMetric; name: string }) {
  const query = useQuery({
    queryKey: ['admin-adoption', 'series'],
    queryFn: () => adoptionApi(api).series(),
  })
  if (query.isPending) return <StateView state="loading" message="Loading trends…" />
  if (query.isError) return <StateView state="failed" message="Failed to load trends." />
  const active = query.data.some((day) => day[metric] > 0)
  return (
    <Chart
      kind="line"
      data={
        active
          ? query.data.map((day) => ({ ...day, label: dayLabel.format(new Date(day.day)) }))
          : []
      }
      xKey="label"
      series={[{ dataKey: metric, name, color: 1 }]}
      valueFormatter={formatCount}
      empty={`No ${name.toLowerCase()} in the last 30 days.`}
    />
  )
}

const SKILL_COLUMNS: Column<AdoptionSkillRow>[] = [
  { id: 'skill', header: 'Skill', cell: (row) => <code>{row.skill_name}</code> },
  { id: 'invocations', header: 'Invocations', cell: (row) => formatCount(row.invocations) },
  { id: 'users', header: 'Users', cell: (row) => formatCount(row.distinct_users) },
]

function SkillsTable({ api, window }: { api: ApiClient; window: AdoptionWindow }) {
  const query = useQuery({
    queryKey: ['admin-adoption', 'top-skills', window],
    queryFn: () => adoptionApi(api).topSkills(window),
  })
  return (
    <IndexBody<AdoptionSkillRow>
      columns={SKILL_COLUMNS}
      rows={query.data}
      rowKey={(row) => row.skill_name}
      state={
        query.isPending
          ? 'loading'
          : query.isError
            ? 'failed'
            : query.data.length === 0
              ? 'empty'
              : 'ready'
      }
      tableClassName="ds-table"
      messages={{
        loading: 'Loading skills…',
        empty: 'No skill usage in this window.',
        failed: 'Failed to load skills.',
      }}
    />
  )
}

function Person({ row }: { row: AdoptionUserRow }) {
  if (!row.registered) {
    return <span className="tw:text-muted-foreground">{row.username || row.user_id || '—'}</span>
  }
  const email = row.email ?? ''
  const named = row.name && row.name !== email
  const label = (
    <span className="tw:flex tw:items-center tw:gap-2">
      <Avatar user={{ name: row.name ?? undefined, email }} size={32} />
      <span className="tw:flex tw:flex-col">
        <strong>{named ? row.name : email || row.username}</strong>
        {named && email && <small className="tw:text-muted-foreground">{email}</small>}
      </span>
    </span>
  )
  return row.user_id ? <a href={`/admin/adoption/users/${row.user_id}`}>{label}</a> : label
}

function userColumns(now: number): Column<AdoptionUserRow>[] {
  return [
    { id: 'person', header: 'User', cell: (row) => <Person row={row} /> },
    { id: 'time', header: 'Time spent', cell: (row) => `${row.active_hours}h` },
    { id: 'sessions', header: 'Sessions', cell: (row) => formatCount(row.sessions) },
    { id: 'prompts', header: 'Prompts', cell: (row) => formatCount(row.prompts) },
    { id: 'tokens', header: 'Tokens', cell: (row) => formatCount(row.tokens) },
    { id: 'cost', header: 'Cost', cell: (row) => formatUsd(row.cost_usd) },
    { id: 'last', header: 'Last active', cell: (row) => formatRelative(row.last_active, now) },
  ]
}

function UsersTable({
  api,
  window,
  term,
}: {
  api: ApiClient
  window: AdoptionWindow
  term: string
}) {
  const q = useDebounced(term.trim(), SEARCH_DELAY_MS)
  const query = useQuery({
    queryKey: ['admin-adoption', 'top-users', window, q],
    queryFn: () => adoptionApi(api).topUsers(window, q),
    placeholderData: keepPreviousData,
  })
  const state = query.isPending
    ? 'loading'
    : query.isError
      ? 'failed'
      : query.data.length > 0
        ? 'ready'
        : q
          ? 'nothing_found'
          : 'empty'
  return (
    <IndexBody<AdoptionUserRow>
      columns={userColumns(Date.now())}
      rows={query.data}
      rowKey={(row) => row.user_id ?? row.username ?? row.email ?? ''}
      state={state}
      tableClassName="ds-table"
      messages={{
        loading: 'Loading users…',
        empty: 'No activity in this window.',
        nothingFound: 'No users match.',
        failed: 'Failed to load users.',
      }}
    />
  )
}

export interface AdoptionContext {
  api: ApiClient
  window: AdoptionWindow
  term: string
  setTerm: (term: string) => void
}

export function adoptionSections(kpis: AdoptionKpis, context: AdoptionContext): DetailSection[] {
  const { api, window, term, setTerm } = context
  return [
    {
      id: 'overview',
      title: 'This window',
      frame: false,
      body: <KpiTiles label="Adoption in the selected window" tiles={kpiTiles(kpis)} columns={4} />,
    },
    ...TRENDS.map(({ metric, title, name }) => ({
      id: `trend-${metric}`,
      title,
      meta: 'Last 30 days',
      body: <TrendChart api={api} metric={metric} name={name} />,
    })),
    {
      id: 'skills',
      title: 'Top skills',
      body: <SkillsTable api={api} window={window} />,
    },
    {
      id: 'users',
      title: 'Users by activity',
      meta: 'Top 10',
      actions:
        kpis.active_users > 0 || term ? (
          <ListSearch count={kpis.active_users} noun={PEOPLE} value={term} onChange={setTerm} />
        ) : undefined,
      body: <UsersTable api={api} window={window} term={term} />,
    },
  ]
}
