import { AppLink } from '../../patterns/AppLink'
import { PersonAvatar } from '../../patterns/PersonAvatar'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import {
  IndexBody,
  InfoTip,
  KpiTiles,
  ListSearch,
  LoadFailed,
  StateView,
  matchesAllTerms,
  type Column,
  type DetailSection,
  type KpiTile,
  TimeRange,
  type TimeRangeOption,
  Timestamp,
  formatAbsolute,
} from '../../patterns'
import {
  ADOPTION_WINDOWS,
  adoptionApi,
  type AdoptionDay,
  type AdoptionKpis,
  type AdoptionSkillRow,
  type AdoptionUserRow,
  type AdoptionWindow,
} from './api'
import { formatNumber, formatUsd as dollars } from '../../patterns/numberFormat'
import { HomeUsage, type HomeSearch } from './HomeUsage'
import { personLabel } from '../../patterns/personLabel'
import { loadFailureReason } from '../../api/errorMessages'

const PEOPLE = { one: 'person', other: 'people' }
const SKILLS = { one: 'skill', other: 'skills' }
const TOP_SKILLS = 10
export function formatCount(value: number): string {
  if (value >= 1e6) return `${formatNumber(value / 1e6, { digits: 1, fixed: true })}M`
  if (value >= 1e4) return `${Math.round(value / 1e3)}k`
  if (value >= 1e3) return `${formatNumber(value / 1e3, { digits: 1, fixed: true })}k`
  return String(value)
}

export function formatUsd(value: number | null): string {
  if (value == null) return '—'
  if (value === 0) return '$0.00'
  if (value < 0.01) return '<$0.01'
  return dollars(value)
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
    {
      label: 'Connector activity',
      value: formatCount(kpis.connector_calls),
      footnote: `tool calls from ${kpis.connector_users} users`,
    },
  ]
}

type TrendMetric = Exclude<keyof AdoptionDay, 'day' | 'wall_hours'>

const TRENDS: { metric: TrendMetric; label: string; format: (value: number) => string }[] = [
  { metric: 'active_users', label: 'Active users / day', format: formatCount },
  { metric: 'active_hours', label: 'Active hours / day', format: (value) => `${value}h` },
  { metric: 'sessions', label: 'Sessions / day', format: formatCount },
  { metric: 'skill_invocations', label: 'Skill invocations / day', format: formatCount },
  { metric: 'prompts', label: 'Prompts / day', format: formatCount },
  { metric: 'tokens', label: 'Tokens / day', format: formatCount },
  { metric: 'connector_calls', label: 'Connector activity / day', format: formatCount },
]

function trendTiles(days: AdoptionDay[]): KpiTile[] {
  const data = days.map((day) => ({ ...day, label: formatAbsolute(day.day, { dateOnly: true }) }))
  const today = days.at(-1)
  return TRENDS.map(({ metric, label, format }) => ({
    label,
    value: format(today?.[metric] ?? 0),
    footnote: 'today',
    spark: { data, xKey: 'label', dataKey: metric, name: label },
  }))
}

function Trends({ api }: { api: ApiClient }) {
  const query = useQuery({
    queryKey: ['admin-adoption', 'series'],
    queryFn: () => adoptionApi(api).series(),
  })
  if (query.isPending) return <StateView state="loading" message="Loading trends…" />
  if (query.isError) return <LoadFailed what="the trends" query={query} />
  return <KpiTiles label="Daily trends" tiles={trendTiles(query.data)} columns={3} />
}

const SKILL_COLUMNS: Column<AdoptionSkillRow>[] = [
  { id: 'skill', header: 'Skill', cell: (row) => <code>{row.skill_name}</code> },
  { id: 'invocations', header: 'Invocations', cell: (row) => formatCount(row.invocations) },
  { id: 'users', header: 'Users', cell: (row) => formatCount(row.distinct_users) },
]

function SkillsTable({
  api,
  window,
  term,
}: {
  api: ApiClient
  window: AdoptionWindow
  term: string
}) {
  const query = useQuery({
    queryKey: ['admin-adoption', 'top-skills', window],
    queryFn: () => adoptionApi(api).topSkills(window),
  })
  const rows = query.data?.filter((row) => matchesAllTerms(row.skill_name, term))
  return (
    <IndexBody<AdoptionSkillRow>
      columns={SKILL_COLUMNS}
      rows={rows}
      rowKey={(row) => row.skill_name}
      state={
        query.isPending
          ? 'loading'
          : query.isError
            ? 'failed'
            : query.data.length === 0
              ? 'empty'
              : rows?.length === 0
                ? 'nothing_found'
                : 'ready'
      }
      tableClassName="ds-table"
      messages={{
        loading: 'Loading skills…',
        empty: 'No skill usage in this window.',
        nothingFound: 'No skills match.',
        failed: `Couldn't load the skills. ${loadFailureReason(query.error)}`,
      }}
      onRetry={() => void query.refetch()}
    />
  )
}

const UPLOAD_ONLY_LABEL = 'Uploads only'
export const UPLOAD_ONLY_TIP = 'Why uploads only'
export const UPLOAD_ONLY_HINT =
  'This person has no session telemetry, so only the sessions they uploaded from their workspace count here. Their Codex sessions and sessions in other folders are missing.'

function UploadOnlyMark() {
  return (
    <span className="tw:inline-flex tw:items-center tw:text-sm tw:text-muted-foreground">
      {UPLOAD_ONLY_LABEL}
      <InfoTip label={UPLOAD_ONLY_TIP}>{UPLOAD_ONLY_HINT}</InfoTip>
    </span>
  )
}

function PersonName({ row }: { row: AdoptionUserRow }) {
  if (!row.registered) {
    return (
      <span className="tw:text-muted-foreground" title={row.user_id ?? undefined}>
        {personLabel({ id: row.user_id, name: row.user_id ? null : row.username })}
      </span>
    )
  }
  const email = row.email ?? ''
  const named = row.name && row.name !== email
  const label = (
    <span className="tw:flex tw:items-center tw:gap-2">
      <PersonAvatar aria-hidden user={{ name: row.name ?? undefined, email }} size={32} />
      <span className="tw:flex tw:flex-col">
        <strong>{named ? row.name : email || row.username}</strong>
        {named && email && <small className="tw:text-muted-foreground">{email}</small>}
      </span>
    </span>
  )
  return row.user_id ? (
    <AppLink href={`/admin/adoption/users/${row.user_id}`}>{label}</AppLink>
  ) : (
    label
  )
}

function Person({ row }: { row: AdoptionUserRow }) {
  if (!row.upload_only) return <PersonName row={row} />
  return (
    <span className="tw:flex tw:items-center tw:gap-2">
      <PersonName row={row} />
      <UploadOnlyMark />
    </span>
  )
}

export function userColumns(rows: AdoptionUserRow[]): Column<AdoptionUserRow>[] {
  return [
    { id: 'rank', header: '#', cell: (row) => rows.indexOf(row) + 1 },
    { id: 'person', header: 'User', cell: (row) => <Person row={row} /> },
    { id: 'time', header: 'Time spent', cell: (row) => `${row.active_hours}h` },
    { id: 'sessions', header: 'Sessions', cell: (row) => formatCount(row.sessions) },
    { id: 'prompts', header: 'Prompts', cell: (row) => formatCount(row.prompts) },
    { id: 'tokens', header: 'Tokens', cell: (row) => formatCount(row.tokens) },
    {
      id: 'connector',
      header: 'Connector activity',
      cell: (row) => formatCount(row.connector_calls),
    },
    { id: 'cost', header: 'Cost', cell: (row) => formatUsd(row.cost_usd) },
    { id: 'last', header: 'Last active', cell: (row) => <Timestamp value={row.last_active} /> },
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
  const q = term.trim()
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
      columns={userColumns(query.data ?? [])}
      rows={query.data}
      rowKey={(row) => row.user_id ?? row.username ?? row.email ?? ''}
      state={state}
      tableClassName="ds-table"
      messages={{
        loading: 'Loading users…',
        empty: 'No activity in this window.',
        nothingFound: 'No users match.',
        failed: `Couldn't load the users. ${loadFailureReason(query.error)}`,
      }}
      onRetry={() => void query.refetch()}
    />
  )
}

export const WINDOW_OPTIONS: TimeRangeOption<AdoptionWindow>[] = ADOPTION_WINDOWS.map((choice) => ({
  value: choice,
  label: { '24h': 'Today', '7d': '7d', '30d': '30d' }[choice],
  title: {
    '24h': 'Today (UTC)',
    '7d': 'Last 7 calendar days (UTC)',
    '30d': 'Last 30 calendar days (UTC)',
  }[choice],
}))

export interface AdoptionContext {
  api: ApiClient
  window: AdoptionWindow
  onWindowChange: (window: AdoptionWindow) => void
  term: string
  setTerm: (term: string) => void
  committedTerm: string
  skillTerm: string
  setSkillTerm: (term: string) => void
  homeSearch: HomeSearch
}

export function adoptionSections(kpis: AdoptionKpis, context: AdoptionContext): DetailSection[] {
  const {
    api,
    window,
    onWindowChange,
    term,
    setTerm,
    committedTerm,
    skillTerm,
    setSkillTerm,
    homeSearch,
  } = context
  return [
    {
      id: 'overview',
      title: 'This window',
      frame: false,
      actions: <TimeRange value={window} options={WINDOW_OPTIONS} onChange={onWindowChange} />,
      body: <KpiTiles label="Adoption in the selected window" tiles={kpiTiles(kpis)} columns={4} />,
    },
    {
      id: 'home',
      title: 'Home',
      meta: 'Who opens Home, on how many days, and what they open from it',
      frame: false,
      body: <HomeUsage api={api} window={window} search={homeSearch} />,
    },
    {
      id: 'trends',
      title: 'Daily trends',
      meta: 'Last 30 calendar days (UTC) · per day',
      frame: false,
      body: <Trends api={api} />,
    },
    {
      id: 'skills',
      title: 'Top skills',
      meta: 'Top 10',
      actions:
        kpis.distinct_skills > 0 || skillTerm ? (
          <ListSearch
            count={Math.min(kpis.distinct_skills, TOP_SKILLS)}
            noun={SKILLS}
            value={skillTerm}
            onChange={setSkillTerm}
          />
        ) : undefined,
      body: <SkillsTable api={api} window={window} term={skillTerm} />,
    },
    {
      id: 'users',
      title: 'Users by activity',
      meta: 'Top 10',
      actions:
        kpis.active_users > 0 || term ? (
          <ListSearch count={kpis.active_users} noun={PEOPLE} value={term} onChange={setTerm} />
        ) : undefined,
      body: <UsersTable api={api} window={window} term={committedTerm} />,
    },
  ]
}
