import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import {
  IndexBody,
  KpiTiles,
  ListSearch,
  LoadFailed,
  Note,
  StateView,
  matchesAllTerms,
  type Column,
  type DetailSection,
  type KpiTile,
  TimeRange,
  formatAbsolute,
} from '../../patterns'
import type { AdoptionWindow } from '../admin-adoption/api'
import {
  UPLOAD_ONLY_HINT,
  WINDOW_OPTIONS,
  formatCount,
  formatUsd,
} from '../admin-adoption/sections'
import {
  adoptionUserApi,
  type AdoptionUserDay,
  type AdoptionUserDetail,
  type AdoptionUserKpis,
} from './api'
import { pluralWord } from '../../patterns/pluralize'
import { loadFailureReason } from '../../api/errorMessages'

const TOP = 10
const SKILLS = { one: 'skill', other: 'skills' }
const TOOLS = { one: 'tool', other: 'tools' }

function costFootnote(kpis: AdoptionUserKpis): string {
  const unpriced = kpis.cost_unpriced_sessions
  if (!unpriced) return 'those tokens, priced'
  const sessions = `${formatCount(unpriced)} legacy ${pluralWord(unpriced, 'session')}`
  const tokens = kpis.cost_unpriced_tokens
    ? ` (${formatCount(kpis.cost_unpriced_tokens)} tokens)`
    : ''
  return `${sessions}${tokens} not priced`
}

function kpiTiles(kpis: AdoptionUserKpis): KpiTile[] {
  return [
    {
      label: 'Time spent',
      value: `${kpis.active_hours}h`,
      footnote: `${kpis.wall_hours}h wall-clock`,
    },
    {
      label: 'Sessions',
      value: formatCount(kpis.sessions),
      footnote: `active ${kpis.active_days} days`,
    },
    { label: 'Prompts', value: formatCount(kpis.prompts), footnote: 'user messages' },
    { label: 'Tokens', value: formatCount(kpis.tokens), footnote: 'in + out + cache' },
    { label: 'Cost', value: formatUsd(kpis.cost_usd), footnote: costFootnote(kpis) },
    {
      label: 'Tool calls',
      value: formatCount(kpis.tool_calls),
      footnote: `${formatCount(kpis.tool_errors)} errors`,
    },
    {
      label: 'Connector activity',
      value: formatCount(kpis.connector_calls),
      footnote: 'tool calls from Claude connectors',
    },
    { label: 'Distinct skills', value: formatCount(kpis.distinct_skills), footnote: 'used' },
    { label: 'Distinct tools', value: formatCount(kpis.distinct_tools), footnote: 'used' },
    { label: 'Primary model', value: kpis.models[0]?.model ?? '—', footnote: 'most used' },
  ]
}

type TrendMetric = Exclude<keyof AdoptionUserDay, 'day' | 'wall_hours'>

const TRENDS: { metric: TrendMetric; label: string; format: (value: number) => string }[] = [
  { metric: 'active_hours', label: 'Active hours / day', format: (value) => `${value}h` },
  { metric: 'sessions', label: 'Sessions / day', format: formatCount },
  { metric: 'prompts', label: 'Prompts / day', format: formatCount },
  { metric: 'tokens', label: 'Tokens / day', format: formatCount },
  { metric: 'tool_calls', label: 'Tool calls / day', format: formatCount },
  { metric: 'skill_invocations', label: 'Skill invocations / day', format: formatCount },
  { metric: 'connector_calls', label: 'Connector activity / day', format: formatCount },
]

function trendTiles(days: AdoptionUserDay[]): KpiTile[] {
  const data = days.map((day) => ({ ...day, label: formatAbsolute(day.day, { dateOnly: true }) }))
  const today = days.at(-1)
  return TRENDS.map(({ metric, label, format }) => ({
    label,
    value: format(today?.[metric] ?? 0),
    footnote: 'today',
    spark: { data, xKey: 'label', dataKey: metric, name: label },
  }))
}

function Trends({ api, userId }: { api: ApiClient; userId: string }) {
  const query = useQuery({
    queryKey: ['admin-adoption-user', userId, 'series'],
    queryFn: () => adoptionUserApi(api, userId).series(),
  })
  if (query.isPending) return <StateView state="loading" message="Loading trends…" />
  if (query.isError) return <LoadFailed what="the trends" query={query} />
  return <KpiTiles label="Daily trends" tiles={trendTiles(query.data)} columns={3} />
}

interface Ranked {
  name: string
  invocations: number
}

function rankColumns(header: string): Column<Ranked>[] {
  return [
    { id: 'name', header, cell: (row) => <code>{row.name}</code> },
    { id: 'invocations', header: 'Invocations', cell: (row) => formatCount(row.invocations) },
  ]
}

function RankTable({
  api,
  userId,
  window,
  term,
  kind,
}: {
  api: ApiClient
  userId: string
  window: AdoptionWindow
  term: string
  kind: 'skills' | 'tools'
}) {
  const query = useQuery({
    queryKey: ['admin-adoption-user', userId, kind, window],
    queryFn: async (): Promise<Ranked[]> => {
      const client = adoptionUserApi(api, userId)
      if (kind === 'skills') {
        const rows = await client.topSkills(window)
        return rows.map((row) => ({ name: row.skill_name, invocations: row.invocations }))
      }
      const rows = await client.topTools(window)
      return rows.map((row) => ({ name: row.tool_name, invocations: row.invocations }))
    },
  })
  const rows = query.data?.filter((row) => matchesAllTerms(row.name, term))
  return (
    <IndexBody<Ranked>
      columns={rankColumns(kind === 'skills' ? 'Skill' : 'Tool')}
      rows={rows}
      rowKey={(row) => row.name}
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
        loading: `Loading ${kind}…`,
        empty: `No ${kind} in this window.`,
        nothingFound: `No ${kind} match.`,
        failed: `Couldn't load the ${kind}. ${loadFailureReason(query.error)}`,
      }}
      onRetry={() => void query.refetch()}
    />
  )
}

export interface AdoptionUserContext {
  api: ApiClient
  userId: string
  window: AdoptionWindow
  onWindowChange: (window: AdoptionWindow) => void
  skillTerm: string
  setSkillTerm: (term: string) => void
  toolTerm: string
  setToolTerm: (term: string) => void
}

export function adoptionUserNotes({ kpis }: AdoptionUserDetail): ReactNode {
  if (!kpis.upload_only) return null
  return (
    <Note
      tone="warn"
      heading="These numbers count only uploaded sessions"
      actions={[{ label: 'About session telemetry', href: '/documentation/session-telemetry' }]}
    >
      {UPLOAD_ONLY_HINT}
    </Note>
  )
}

export function adoptionUserSections(
  { kpis }: AdoptionUserDetail,
  context: AdoptionUserContext,
): DetailSection[] {
  const { api, userId, window, onWindowChange, skillTerm, setSkillTerm, toolTerm, setToolTerm } =
    context
  return [
    {
      id: 'overview',
      title: 'This window',
      frame: false,
      actions: <TimeRange value={window} options={WINDOW_OPTIONS} onChange={onWindowChange} />,
      body: <KpiTiles label="Per-user adoption metrics" tiles={kpiTiles(kpis)} columns={3} />,
    },
    {
      id: 'trends',
      title: 'Daily trends',
      meta: 'last 30 calendar days (UTC) · per day',
      frame: false,
      body: <Trends api={api} userId={userId} />,
    },
    {
      id: 'skills',
      title: 'Top skills',
      meta: 'Top 10',
      actions:
        kpis.distinct_skills > 0 || skillTerm ? (
          <ListSearch
            count={Math.min(kpis.distinct_skills, TOP)}
            noun={SKILLS}
            value={skillTerm}
            onChange={setSkillTerm}
          />
        ) : undefined,
      body: <RankTable api={api} userId={userId} window={window} term={skillTerm} kind="skills" />,
    },
    {
      id: 'tools',
      title: 'Top tools',
      meta: 'Top 10',
      actions:
        kpis.distinct_tools > 0 || toolTerm ? (
          <ListSearch
            count={Math.min(kpis.distinct_tools, TOP)}
            noun={TOOLS}
            value={toolTerm}
            onChange={setToolTerm}
          />
        ) : undefined,
      body: <RankTable api={api} userId={userId} window={window} term={toolTerm} kind="tools" />,
    },
  ]
}
