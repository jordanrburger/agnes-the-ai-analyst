import { Badge, Button, Select, Textarea } from '@keboola/design'
import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
  type UseInfiniteQueryResult,
  type UseQueryResult,
} from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError, loadFailureReason } from '../../api/errorMessages'
import {
  AppLink,
  Chart,
  ConfirmAction,
  FactList,
  IndexBody,
  KpiTiles,
  ListSearch,
  LoadFailed,
  Note,
  SkeletonText,
  StateView,
  type NoteItem,
  ViewTabs,
  type Column,
  type DetailSection,
  type KpiTile,
  TimeRange,
  Timestamp,
  formatTimestamp,
  matchesAllTerms,
} from '../../patterns'
import { formatCount, formatUsd } from '../admin-adoption/sections'
import { enterpriseSections, type EnterpriseState } from './claudeEnterprise'
import { RatingsTable, ratingColumns } from '../admin-session-analysis/ratings'
import { LeaderboardPerson } from './leaderboardPerson'

import {
  meActivityApi,
  PERIOD_CHOICES,
  queriesPagesQuery,
  SESSIONS_PAGE,
  sessionsQuery,
  syncPagesQuery,
  tokensQuery,
  type Rating,
  type ActivityLeaderboard,
  type ActivitySkills,
  type ActivityStrip,
  type ActivitySummary,
  type AuditEventRow,
  type SelfSessionRow,
  type SelfTokens,
} from './api'
import { ApiError, errorDetail } from '../../api/errors'
import { toast } from '../../patterns/toast'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { formatNumber } from '../../patterns/numberFormat'
import { useUrlSearchTerm } from '../../patterns/listState'

export const RECORD_VIEWS = ['sessions', 'ratings', 'tokens', 'queries', 'sync'] as const
export type RecordView = (typeof RECORD_VIEWS)[number]
export const RHYTHM_METRICS = ['sessions', 'tokens', 'prompts'] as const
export const DEFAULT_RHYTHM = 'tokens' satisfies (typeof RHYTHM_METRICS)[number]
export type RhythmMetric = (typeof RHYTHM_METRICS)[number]

export interface ActivityContext {
  api: ApiClient
  view: RecordView
  rhythm: RhythmMetric
  days: number
  offset: number
  updating: boolean
  summary: Pick<UseQueryResult<ActivitySummary>, 'data' | 'isError' | 'refetch'>
  onOffsetChange: (offset: number) => void
  onDaysChange: (days: number) => void
  onRhythmChange: (metric: RhythmMetric) => void
  onViewChange: (view: RecordView) => void
  enterprise: EnterpriseState
}

const RECORD_LABELS: Record<RecordView, string> = {
  sessions: 'Sessions',
  ratings: 'Ratings',
  tokens: 'Tokens & cost',
  queries: 'Data you read',
  sync: 'Workspace syncs',
}

const RHYTHM_LABELS: Record<RhythmMetric, string> = {
  sessions: 'Sessions',
  tokens: 'Tokens',
  prompts: 'Prompts',
}

const RHYTHM_NOTES: Record<RhythmMetric, string> = {
  sessions: 'Sessions per day.',
  tokens: 'Tokens over time. Includes input, output, cache read and cache write.',
  prompts: 'Prompts per day — messages you typed to an agent.',
}

function useTokens(api: ApiClient, days: number) {
  return useQuery(tokensQuery(api, days))
}

function Busy({
  on,
  className,
  children,
}: {
  on: boolean
  className?: string
  children: ReactNode
}) {
  return (
    <div className={className} aria-busy={on || undefined}>
      {children}
    </div>
  )
}

function SummaryBlock({
  ctx,
  className,
  children,
}: {
  ctx: ActivityContext
  className?: string
  children: (summary: ActivitySummary) => ReactNode
}) {
  const { data, isError } = ctx.summary
  return (
    <Busy on={ctx.updating} className={className}>
      {data ? (
        children(data)
      ) : isError ? (
        <LoadFailed what="this part of your activity" query={ctx.summary} />
      ) : (
        <StateView state="loading" message="Loading your activity…" />
      )}
    </Busy>
  )
}

function tokenTotal(totals: SelfTokens['totals']): number {
  return totals.input + totals.output + totals.cache_read + totals.cache_creation
}

function formatCost(totals: SelfTokens['totals']): string {
  if (totals.cost_complete !== false) return formatUsd(totals.cost_usd ?? null)
  return totals.cost_usd ? `${formatUsd(totals.cost_usd)} + unknown` : 'unknown (no price table)'
}

function RhythmSelect({
  metric,
  onChange,
}: {
  metric: RhythmMetric
  onChange: (metric: RhythmMetric) => void
}) {
  return (
    <div className="tw:w-40">
      <Select
        aria-label="Metric"
        items={RHYTHM_METRICS.map((choice) => ({ value: choice, label: RHYTHM_LABELS[choice] }))}
        value={metric}
        onValueChange={(value) => onChange(value as RhythmMetric)}
      />
    </div>
  )
}

const PENDING_VALUE = (
  <>
    <SkeletonText width={50} size="title" />
    <span className="tw:sr-only">Loading</span>
  </>
)

function TokenTotalValue({ api, days }: { api: ApiClient; days: number }) {
  const tokens = useTokens(api, days)
  if (tokens.isError) return <>—</>
  if (!tokens.data) return PENDING_VALUE
  return <>{formatCount(tokenTotal(tokens.data.totals))}</>
}

function overviewTiles(ctx: ActivityContext): KpiTile[] {
  const days = ctx.summary.data?.days ?? ctx.days
  const strip = ctx.summary.data?.strip
  const num = (pick: (strip: ActivityStrip) => number) =>
    strip ? formatNumber(pick(strip)) : PENDING_VALUE
  return [
    {
      label: 'Tokens',
      value: <TokenTotalValue api={ctx.api} days={days} />,
      footnote: 'Input, output and cache tokens',
    },
    {
      label: 'Active days',
      value: num((s) => s.active_days),
      footnote: `Out of the last ${days} days`,
    },
    {
      label: 'Sessions',
      value: num((s) => s.sessions),
      footnote:
        strip && strip.pending_sessions > 0
          ? `${strip.pending_sessions} more waiting to be processed`
          : 'Each one a chance to make progress',
    },
    {
      label: 'Tools explored',
      value: num((s) => s.tools_explored),
      footnote: 'Distinct tools your sessions used',
    },
    {
      label: 'Data you read',
      value: num((s) => s.distinct_resources),
      footnote: strip?.resources_sampled
        ? 'Distinct tables in your newest 500 queries'
        : 'Distinct tables your queries touched',
    },
  ]
}

function milestoneText(milestone: ActivityStrip['milestones'][number]): string {
  if (milestone.state === 'reached') return 'Milestone reached'
  if (milestone.state === 'too_far') return 'Choose a longer range'
  const remaining = milestone.remaining ?? 0
  return `${pluralize(remaining, 'day', 'days')} to go`
}

function RhythmChart({
  strip,
  metric,
  api,
  days,
  refetchSummary,
}: {
  strip: ActivityStrip
  metric: RhythmMetric
  api: ApiClient
  days: number
  refetchSummary: () => unknown
}) {
  const tokens = useTokens(api, days)
  if (metric !== 'tokens') {
    if (!strip.daily_available)
      return (
        <LoadFailed
          what={`the daily ${RHYTHM_LABELS[metric].toLowerCase()}`}
          query={{ refetch: refetchSummary }}
          reason="The daily breakdown didn't load with the rest of your activity."
        />
      )
    return (
      <Chart
        label={`Daily ${RHYTHM_LABELS[metric].toLowerCase()} in the last ${days} days`}
        kind="bar"
        data={strip.daily}
        xKey="label"
        series={[
          { dataKey: metric, name: RHYTHM_LABELS[metric], color: metric === 'sessions' ? 1 : 2 },
        ]}
        empty={`No ${RHYTHM_LABELS[metric].toLowerCase()} on any day of this period.`}
      />
    )
  }
  if (tokens.isError) return <LoadFailed what="the token usage" query={tokens} />
  if (!tokens.data) return <StateView state="loading" message="Loading token usage…" />
  const byDay = new Map(tokens.data.daily.map((day) => [day.day, day.total]))
  const data = strip.daily.map((day) => ({ label: day.label, tokens: byDay.get(day.day) ?? 0 }))
  return (
    <Chart
      label={`Daily token usage in the last ${days} days`}
      kind="bar"
      data={data}
      xKey="label"
      series={[{ dataKey: 'tokens', name: 'Tokens', color: 3 }]}
      valueFormatter={formatCount}
      empty="No tokens spent on any day of this period."
    />
  )
}

function CountList({
  title,
  rows,
  empty,
}: {
  title: string
  rows: ActivityStrip['top_tools']
  empty: string
}) {
  return (
    <div>
      <h3 className="tw:m-0 tw:mb-2 tw:text-sm tw:font-semibold">{title}</h3>
      {rows.length === 0 ? (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{empty}</p>
      ) : (
        <FactList
          wrapLabels
          facts={rows.map((row) => ({ label: row.name, value: formatNumber(row.count) }))}
        />
      )}
    </div>
  )
}

function TokenSummary({ api, days }: { api: ApiClient; days: number }) {
  const tokens = useTokens(api, days)
  if (tokens.isError) return <LoadFailed what="the token data" query={tokens} />
  if (!tokens.data) return <StateView state="loading" message="Loading token data…" />
  const { totals } = tokens.data
  return (
    <Busy on={tokens.isPlaceholderData}>
      <FactList
        layout="grid"
        facts={[
          { label: 'Tokens in total', value: formatNumber(tokenTotal(totals)) },
          { label: 'Estimated cost', value: formatCost(totals) },
          { label: 'Input', value: formatNumber(totals.input) },
          { label: 'Output', value: formatNumber(totals.output) },
          { label: 'Cache read', value: formatNumber(totals.cache_read) },
          { label: 'Cache write', value: formatNumber(totals.cache_creation) },
        ]}
      />
    </Busy>
  )
}

export function recordHref(
  days: number,
  view: RecordView,
  rhythm: RhythmMetric = DEFAULT_RHYTHM,
): string {
  return `/me/activity?days=${days}&view=${view}${rhythm === DEFAULT_RHYTHM ? '' : `&rhythm=${rhythm}`}`
}

export const UPLOAD_ONLY_TITLE = 'Only sessions uploaded from your workspace are counted'

type ActivityNote = NoteItem & { title: string }

function uploadOnlyItem(summary: ActivitySummary): ActivityNote | null {
  if (summary.upload_only !== true) return null
  return {
    id: 'upload-only',
    tone: 'warn',
    title: UPLOAD_ONLY_TITLE,
    detail: (
      <>
        Codex sessions and sessions you run in other folders reach these numbers only with session
        telemetry. To count them, run <code>agnes telemetry enable</code> on each computer you work
        on.
      </>
    ),
    action: { label: 'About session telemetry', href: '/documentation/session-telemetry' },
  }
}

function emptyItem(summary: ActivitySummary): ActivityNote | null {
  const { strip, days } = summary
  if (strip.sessions > 0) return null
  if (strip.pending_sessions > 0) {
    const count = strip.pending_sessions
    return {
      id: 'pending',
      tone: 'neutral',
      title: 'Your sessions are on their way',
      detail: `${pluralize(count, 'session', 'sessions')} from the last ${days} days ${pluralWord(count, 'is', 'are')} uploaded and waiting to be processed — the Sessions view below already lists ${pluralWord(count, 'it', 'them')}. Your rhythm, your favourite tools and what your sessions cost fill in once the usage processor has run.`,
    }
  }
  return {
    id: 'empty',
    tone: 'neutral',
    title: 'A fresh start',
    detail: `There is no activity in the last ${days} days yet. Open your workspace and start a session — your rhythm, your favourite tools and what your sessions cost appear here as you go.${days < 90 ? ' Or choose a longer range above.' : ''}`,
  }
}

export function activityNoteItems(summary: ActivitySummary): ActivityNote[] {
  return [uploadOnlyItem(summary), emptyItem(summary)].filter(
    (item): item is ActivityNote => item !== null,
  )
}

export function activityNotes(summary: ActivitySummary | undefined): ReactNode {
  if (!summary) return null
  const items = activityNoteItems(summary)
  const only = items[0]
  if (!only) return null
  if (items.length > 1) return <Note items={items} />
  return (
    <Note tone={only.tone} heading={only.title} actions={only.action ? [only.action] : undefined}>
      {only.detail}
    </Note>
  )
}

export const ACTIVE_DAY_METHOD =
  'An active day is a calendar day with at least one session. Day counts and charts use UTC dates; times in the record below are in your time zone.'

export function overviewMeta(rangeLabel: string, updatingToDays: number | null): string {
  return updatingToDays === null
    ? `Your own picture for ${rangeLabel}. ${ACTIVE_DAY_METHOD}`
    : `Updating to the last ${updatingToDays} days — still showing ${rangeLabel}. ${ACTIVE_DAY_METHOD}`
}

function claudeAccountSections(strip: ActivityStrip): DetailSection[] {
  const accounts = strip.claude_accounts
  if (!accounts) return []
  const organizations = accounts.organizations ?? null
  if (
    accounts.enterprise_org + accounts.other_account + accounts.no_account === 0 &&
    organizations === null
  )
    return []
  return [
    {
      id: 'claude-account',
      title: 'Claude account',
      meta:
        organizations === null
          ? 'How many of your Claude Code sessions ran under each kind of Claude account.'
          : 'How many of your Claude Code sessions ran under each kind of Claude account, and how many different Claude organizations they used.',
      body: (
        <FactList
          layout="grid"
          facts={[
            { label: 'Company Claude Enterprise', value: formatNumber(accounts.enterprise_org) },
            { label: 'Another account', value: formatNumber(accounts.other_account) },
            { label: 'No account', value: formatNumber(accounts.no_account) },
            { label: 'Not labelled', value: formatNumber(accounts.unknown) },
            ...(organizations === null
              ? []
              : [{ label: 'Different Claude organizations', value: formatNumber(organizations) }]),
          ]}
        />
      ),
      footer: `Sessions active in this period, as in Sessions above. No account means the session used an API key or a cloud provider instead of a Claude sign-in. Not labelled covers sessions from before the label existed, uploaded sessions and other tools.${organizations === null ? '' : ' Different Claude organizations counts the Claude organizations your sessions reported in this period, one per subscription; sessions that reported none are not counted.'}`,
    },
  ]
}

function personalSections(ctx: ActivityContext): DetailSection[] {
  const { days } = ctx
  const shownDays = ctx.summary.data?.days ?? days
  const range = ctx.summary.data?.strip.range_label
  const sections: DetailSection[] = [
    {
      id: 'overview',
      title: 'Your activity',
      frame: false,
      meta: range
        ? overviewMeta(range, ctx.updating ? days : null)
        : `Your own picture for the last ${days} days. ${ACTIVE_DAY_METHOD}`,
      actions: (
        <TimeRange
          value={String(ctx.days)}
          options={PERIOD_CHOICES.map((choice) => ({
            value: String(choice),
            label: `${choice}d`,
            title: `Last ${choice} days`,
          }))}
          onChange={(value) => ctx.onDaysChange(Number(value))}
        />
      ),
      body: (
        <Busy on={ctx.updating}>
          {!ctx.summary.data && ctx.summary.isError ? (
            <LoadFailed what="your activity" query={ctx.summary} />
          ) : (
            <KpiTiles label="Your activity" tiles={overviewTiles(ctx)} columns={3} />
          )}
        </Busy>
      ),
    },
    {
      id: 'milestones',
      title: 'Make it a habit',
      meta: 'Every active day counts.',
      body: (
        <SummaryBlock ctx={ctx}>
          {({ strip }) => (
            <FactList
              layout="grid"
              facts={strip.milestones.map((milestone) => ({
                key: String(milestone.threshold),
                label: `${milestone.threshold} active days`,
                value: milestoneText(milestone),
              }))}
            />
          )}
        </SummaryBlock>
      ),
    },
  ]
  return [
    ...sections,
    {
      id: 'rhythm',
      title: 'Your rhythm',
      meta: RHYTHM_NOTES[ctx.rhythm],
      actions: <RhythmSelect metric={ctx.rhythm} onChange={ctx.onRhythmChange} />,
      body: (
        <SummaryBlock ctx={ctx} className="tw:min-h-52">
          {({ strip }) => (
            <RhythmChart
              strip={strip}
              metric={ctx.rhythm}
              api={ctx.api}
              days={shownDays}
              refetchSummary={ctx.summary.refetch}
            />
          )}
        </SummaryBlock>
      ),
    },
    {
      id: 'toolkit',
      title: 'Your go-to toolkit',
      meta: 'What is helping you get there.',
      body: (
        <SummaryBlock ctx={ctx}>
          {({ strip }) => (
            <div className="tw:grid tw:gap-6 tw:md:grid-cols-2">
              <CountList
                title="Tools"
                rows={strip.top_tools}
                empty="No tool calls recorded in this period yet — they appear once a session has been processed."
              />
              <CountList
                title="Data"
                rows={strip.top_resources}
                empty="No data reads logged in this period."
              />
            </div>
          )}
        </SummaryBlock>
      ),
    },
    ...(ctx.summary.data ? claudeAccountSections(ctx.summary.data.strip) : []),
    {
      id: 'prompts',
      title: 'Your prompts',
      meta: 'Questions and instructions you sent to an agent.',
      body: (
        <SummaryBlock ctx={ctx}>
          {({ strip }) => (
            <>
              <FactList
                layout="grid"
                facts={[
                  { label: 'Prompts', value: formatNumber(strip.prompts.total) },
                  {
                    label: 'Prompted sessions',
                    value: formatNumber(strip.prompts.prompted_sessions),
                  },
                  {
                    label: 'Prompts per session',
                    value:
                      strip.prompts.per_session == null ? '–' : String(strip.prompts.per_session),
                  },
                ]}
              />
              {strip.daily_available && strip.prompts.total > 0 ? (
                <Chart
                  label={`Daily prompts in the last ${shownDays} days`}
                  kind="bar"
                  data={strip.daily}
                  xKey="label"
                  series={[{ dataKey: 'prompts', name: 'Prompts', color: 2 }]}
                  empty="No prompts on any day of this period."
                />
              ) : null}
            </>
          )}
        </SummaryBlock>
      ),
      footer:
        'A prompt is a message you typed, counted apart from tool activity and model calls. The average uses sessions that contain a prompt.',
    },
    {
      id: 'tokens',
      title: 'Tokens & cost',
      meta: 'What your sessions spent in the selected period, and what that is worth.',
      body: <TokenSummary api={ctx.api} days={days} />,
      footer: (
        <AppLink href={`${recordHref(days, 'tokens', ctx.rhythm)}#record`}>
          See the breakdown by model
        </AppLink>
      ),
    },
  ]
}

const leaderboardColumns: Column<ActivityLeaderboard['rows'][number]>[] = [
  { id: 'rank', header: 'Rank', cell: (row) => `#${row.rank}` },
  {
    id: 'person',
    header: 'Person',
    col: { width: '36%' },
    cell: (row) => (
      <LeaderboardPerson
        name={row.display_name}
        team={row.team_label}
        isMe={row.is_me}
        enterprise={row.enterprise}
      />
    ),
  },
  {
    id: 'tokens',
    header: 'Tokens',
    cell: (row) => (
      <div>
        <strong>{formatNumber(row.tokens)}</strong>
        {row.seat_tokens ? (
          <div className="tw:text-sm tw:text-muted-foreground">
            {`of which ${formatNumber(row.seat_tokens)} Claude Enterprise (seat)`}
          </div>
        ) : null}
      </div>
    ),
  },
  { id: 'prompts', header: 'Prompts', cell: (row) => formatNumber(row.prompts) },
  { id: 'active_days', header: 'Active days', cell: (row) => formatNumber(row.active_days) },
]

const claudeOrganizationsColumn: Column<ActivityLeaderboard['rows'][number]> = {
  id: 'claude_organizations',
  header: 'Claude organizations',
  cell: (row) =>
    row.claude_organizations === null || row.claude_organizations === undefined
      ? 'Not reported'
      : formatNumber(row.claude_organizations),
}

const leaderboardColumnsWithOrganizations = [
  ...leaderboardColumns.slice(0, 3),
  claudeOrganizationsColumn,
  ...leaderboardColumns.slice(3),
]

const teamColumns: Column<ActivityLeaderboard['teams'][number]>[] = [
  {
    id: 'team',
    header: 'Team',
    cell: (team) => (
      <div>
        <strong>{team.display_name}</strong>
        <div className="tw:text-sm tw:text-muted-foreground">
          {pluralize(team.members, 'member', 'members')}
        </div>
      </div>
    ),
  },
  { id: 'tokens', header: 'Tokens', cell: (team) => <strong>{formatNumber(team.tokens)}</strong> },
  { id: 'participation', header: 'Participation', cell: (team) => `${team.participation_pct}%` },
  {
    id: 'active',
    header: 'Active members',
    cell: (team) => `${team.active_members} of ${team.members} active`,
  },
]

const LEADERBOARD_UPLOAD_CAVEAT =
  ' A session counts once it reaches the server: for someone without session telemetry, that is only the sessions uploaded from their workspace.'

function leaderboardSections(
  board: ActivityLeaderboard,
  days: number,
  caveat: boolean,
): DetailSection[] {
  const meta = `Who used the most tokens, and how each team is doing. Everyone in the workspace · last ${days} days`
  if (board.state === 'unavailable')
    return [
      {
        id: 'leaderboard',
        title: 'A little friendly competition',
        meta,
        body: (
          <Note tone="warn" heading="The leaderboard is unavailable right now">
            Something went wrong reading this period&apos;s activity — that is different from nobody
            being active. Try again in a moment.
          </Note>
        ),
      },
    ]
  if (board.state === 'empty')
    return [
      {
        id: 'leaderboard',
        title: 'A little friendly competition',
        meta,
        body: (
          <Note tone="neutral" heading="The leaderboard is waiting for its first names">
            {`No one has recorded activity in the last ${days} days. Start a session and you will be first.`}
          </Note>
        ),
      },
    ]
  const onBoard = board.rows.some((row) => row.is_me)
  const topCount = board.top_count ?? 0
  const withSeat = board.with_seat
  const withOrganizations = board.with_organizations ?? false
  const teams = [...board.teams].sort((a, b) => b.tokens - a.tokens)
  return [
    {
      id: 'leaderboard',
      title: 'A little friendly competition',
      meta,
      body: (
        <>
          <h3 className="tw:m-0 tw:mb-1 tw:text-sm tw:font-semibold">
            {topCount > 10 ? `The top 10 · ${topCount} people, ties share a rank` : 'The top 10'}
          </h3>
          <p className="tw:m-0 tw:mb-3 tw:text-sm tw:text-muted-foreground">
            Ranked by tokens used in the selected period, then prompts, then active days. Ties share
            a rank.
          </p>
          <IndexBody
            columns={withOrganizations ? leaderboardColumnsWithOrganizations : leaderboardColumns}
            rows={board.rows}
            rowKey={(row) => String(board.rows.indexOf(row))}
            state="ready"
            tableClassName="ds-table"
            messages={{ loading: 'Loading the leaderboard…', empty: 'Nobody on the board yet.' }}
          />
        </>
      ),
      footer: `Tokens are input, output and cache tokens across a person's sessions in the period${withSeat ? ', plus their Claude Enterprise (seat) usage outside Claude Code' : ''}.${withOrganizations ? " Claude organizations counts the different Claude organizations a person's sessions reported in the period, one per subscription." : ''}${caveat ? LEADERBOARD_UPLOAD_CAVEAT : ''}${onBoard ? '' : ' You are not on the board yet — your first session in this period adds you with its tokens.'}`,
    },
    {
      id: 'teams',
      title: 'Better together',
      meta: 'Teams by total tokens used in the selected period.',
      body:
        teams.length === 0 ? (
          <Note tone="neutral" heading="No teams to compare yet">
            Teams come from the groups an admin sets up, or from the directory when an admin chooses
            it; participation shows here once people in them are active.
          </Note>
        ) : (
          <IndexBody
            columns={teamColumns}
            rows={teams}
            rowKey={(team) => team.name}
            state="ready"
            tableClassName="ds-table"
            messages={{ loading: 'Loading teams…', empty: 'No teams to compare yet.' }}
          />
        ),
      footer:
        teams.length === 0
          ? undefined
          : 'Totals include every team member; participation counts the members with at least one session.',
    },
  ]
}

function Pager({
  newer,
  older,
}: {
  newer?: { pending: boolean; edge?: string; onClick: () => void }
  older: { pending: boolean; edge?: string; onClick: () => void }
}) {
  return (
    <div className="tw:mt-3 tw:flex tw:justify-end tw:gap-2">
      {newer ? (
        <Button
          variant="secondary"
          disabled={newer.pending}
          disabledReason={newer.edge}
          onClick={newer.onClick}
        >
          ‹ Newer
        </Button>
      ) : null}
      <Button
        variant="secondary"
        disabled={older.pending}
        disabledReason={older.edge}
        onClick={older.onClick}
      >
        Older ›
      </Button>
    </div>
  )
}

function Lead({ children }: { children: ReactNode }) {
  return <p className="tw:m-0 tw:mb-3 tw:text-sm tw:text-muted-foreground">{children}</p>
}

function sessionTools(row: SelfSessionRow): number {
  return (row.tool_calls ?? 0) + (row.mcp_calls ?? 0) + (row.subagent_dispatches ?? 0)
}

const RESTRICTION_LABELS: Record<string, string> = {
  restrict: 'Restricted',
  erase: 'To be erased',
  pending: 'Not checked yet',
}

export function ratingScores(scores: SelfSessionRow['scores']): string {
  const entries = Object.entries(scores ?? {})
  if (entries.length === 0) return '—'
  return entries
    .map(([name, entry]) =>
      entry.score == null ? `${name} —` : `${name} ${formatNumber(entry.score, { digits: 1 })}`,
    )
    .join(' · ')
}

function sessionColumns(
  sensitivityEnabled: boolean,
  onRestrict: (row: SelfSessionRow, restricted: boolean) => void,
  busy: boolean,
): Column<SelfSessionRow>[] {
  const columns: Column<SelfSessionRow>[] = [
    { id: 'started', header: 'Started', cell: (row) => <Timestamp value={row.started_at} /> },
    { id: 'model', header: 'Model', cell: (row) => row.primary_model || '—' },
    { id: 'prompts', header: 'Prompts', cell: (row) => formatNumber(row.user_messages ?? 0) },
    { id: 'tools', header: 'Tools', cell: (row) => formatNumber(sessionTools(row)) },
    { id: 'tokens', header: 'Tokens', cell: (row) => formatNumber(row.tokens_total) },
    {
      id: 'processing',
      header: 'Processing',
      cell: (row) => (row.processed ? 'processed' : 'waiting'),
    },
    {
      id: 'download',
      header: 'Download',
      cell: (row) => (row.download_url ? <AppLink href={row.download_url}>Download</AppLink> : '—'),
    },
  ]
  if (!sensitivityEnabled) return columns
  return [
    ...columns,
    {
      id: 'rating',
      header: 'Rating',
      cell: (row) =>
        row.rated_at ? (
          <span className="tw:flex tw:flex-col">
            <span>{ratingScores(row.scores)}</span>
            <small className="tw:text-muted-foreground">
              <Timestamp value={row.rated_at} />
            </small>
          </span>
        ) : (
          <span className="tw:text-muted-foreground">Not rated yet</span>
        ),
    },
    {
      id: 'privacy',
      header: 'Who can read it',
      cell: (row) =>
        row.sensitivity ? (
          <span className="tw:flex tw:flex-col tw:items-start tw:gap-1">
            <Badge variant="pill" color="purple-inverse">
              {RESTRICTION_LABELS[row.sensitivity] ?? 'Restricted'}
            </Badge>
            {row.restricted_by_you && (
              <Button
                type="button"
                variant="secondary"
                size="small"
                disabled={busy}
                onClick={() => onRestrict(row, false)}
              >
                Remove restriction
              </Button>
            )}
          </span>
        ) : row.restrictable ? (
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabled={busy}
            onClick={() => onRestrict(row, true)}
          >
            Restrict
          </Button>
        ) : (
          <span className="tw:text-muted-foreground">Not analysed yet</span>
        ),
    },
  ]
}

function SessionsRecord({
  api,
  days,
  offset,
  setOffset,
}: {
  api: ApiClient
  days: number
  offset: number
  setOffset: (offset: number) => void
}) {
  const sessions = useQuery(sessionsQuery(api, days, offset))
  const queryClient = useQueryClient()
  const [confirming, setConfirming] = useState<SelfSessionRow | null>(null)
  const restrict = useMutation({
    mutationFn: ({ row, restricted }: { row: SelfSessionRow; restricted: boolean }) =>
      meActivityApi(api).restrictSession(row.session_id ?? '', restricted),
    onSuccess: (_, { restricted }) => {
      setConfirming(null)
      toast.success(
        restricted
          ? 'Session restricted: only you and a super admin can read it.'
          : 'Your restriction is removed. A decision by the model or a super admin still applies.',
      )
      void queryClient.invalidateQueries({ queryKey: ['me-activity', 'sessions'] })
    },
    onError: (error) =>
      toast.error(
        error instanceof ApiError && error.status === 404
          ? 'This session has not been analysed yet, so it cannot be restricted.'
          : `Could not change the session: ${errorDetail(error)}`,
      ),
  })
  const total = sessions.data?.total ?? 0
  const paging = sessions.isPlaceholderData
  const lastOffset = Math.floor((Math.max(total, 1) - 1) / SESSIONS_PAGE) * SESSIONS_PAGE
  useEffect(() => {
    if (!paging && total > 0 && offset > lastOffset) setOffset(lastOffset)
  }, [paging, total, offset, lastOffset, setOffset])
  return (
    <>
      <Lead>{`Every session from your Claude Code workspace in the last ${days} days.`}</Lead>
      <IndexBody
        columns={sessionColumns(
          sessions.data?.sensitivity_enabled ?? false,
          (row, restricted) =>
            restricted ? setConfirming(row) : restrict.mutate({ row, restricted }),
          restrict.isPending,
        )}
        rows={sessions.data?.rows}
        rowKey={(row) => row.session_file}
        state={listState(sessions.isError, sessions.data?.rows)}
        tableClassName="ds-table"
        onRetry={() => void sessions.refetch()}
        messages={{
          loading: 'Loading sessions…',
          empty:
            'No sessions in this period — open Claude Code in your workspace and they appear here.',
          failed: couldNotLoad('the sessions', sessions.error),
        }}
        footer={
          total > SESSIONS_PAGE ? (
            <Pager
              newer={{
                pending: paging,
                edge: offset === 0 ? 'These are the newest sessions.' : undefined,
                onClick: () => setOffset(Math.max(0, offset - SESSIONS_PAGE)),
              }}
              older={{
                pending: paging,
                edge:
                  offset + SESSIONS_PAGE >= total ? 'These are the oldest sessions.' : undefined,
                onClick: () => setOffset(offset + SESSIONS_PAGE),
              }}
            />
          ) : null
        }
      />
      <ConfirmAction
        open={confirming !== null}
        title="Restrict this session?"
        body="Only you and a super admin will be able to read this session. Other admins can no longer open it, and it is left out of shared statistics and organization memory. It stays stored, and you can remove the restriction any time."
        confirmLabel="Restrict session"
        busyLabel="Restricting…"
        busy={restrict.isPending}
        tone="primary"
        onCancel={() => setConfirming(null)}
        onConfirm={() => confirming && restrict.mutate({ row: confirming, restricted: true })}
      />
      <Lead>
        Waiting means the session is on the server but its usage has not been counted yet. That
        happens within a few minutes, and its tokens fill in then.
      </Lead>
    </>
  )
}

type ModelRow = SelfTokens['by_model'][number]
type TopSession = SelfTokens['top_sessions'][number]

const modelColumns: Column<ModelRow>[] = [
  { id: 'model', header: 'Model', cell: (row) => row.model || '—' },
  {
    id: 'sessions',
    header: 'Sessions',
    cell: (row) =>
      row.sessions == null && row.turns != null
        ? `${formatNumber(row.turns)} ${pluralWord(row.turns, 'turn')}`
        : formatNumber(row.sessions ?? 0),
  },
  { id: 'input', header: 'Input', cell: (row) => formatNumber(row.input) },
  { id: 'output', header: 'Output', cell: (row) => formatNumber(row.output) },
  {
    id: 'cache',
    header: 'Cache',
    cell: (row) => formatNumber(row.cache_read + row.cache_creation),
  },
  { id: 'total', header: 'Total', cell: (row) => <strong>{formatNumber(row.total)}</strong> },
  {
    id: 'cost',
    header: 'Cost',
    cell: (row) =>
      row.cost_usd == null && row.cost_label ? row.cost_label : formatUsd(row.cost_usd ?? null),
  },
]

const topColumns: Column<TopSession>[] = [
  { id: 'started', header: 'Started', cell: (row) => <Timestamp value={row.started_at} /> },
  { id: 'model', header: 'Model', cell: (row) => row.primary_model || '—' },
  { id: 'total', header: 'Total', cell: (row) => <strong>{formatNumber(row.total)}</strong> },
  {
    id: 'cost',
    header: 'Cost',
    cell: (row) => (row.cost_usd == null ? 'unknown (no price table)' : formatUsd(row.cost_usd)),
  },
]

function TokensRecord({ api, days }: { api: ApiClient; days: number }) {
  const tokens = useTokens(api, days)
  return (
    <>
      <Lead>{`Tokens your sessions spent in the last ${days} days, and what that is worth.`}</Lead>
      <TokenSummary api={api} days={days} />
      {tokens.data && tokens.data.daily.some((day) => day.total > 0) ? (
        <Chart
          label={`Daily token usage in the last ${days} days`}
          kind="bar"
          data={tokens.data.daily}
          xKey="day"
          series={[{ dataKey: 'total', name: 'Tokens', color: 3 }]}
          valueFormatter={formatCount}
          empty="No tokens spent in this period."
        />
      ) : null}
      <h3 className="tw:mt-6 tw:mb-2 tw:text-sm tw:font-semibold">By model</h3>
      <IndexBody
        columns={modelColumns}
        rows={tokens.data?.by_model}
        rowKey={(row) => row.model ?? 'unknown'}
        state={listState(tokens.isError, tokens.data?.by_model)}
        tableClassName="ds-table"
        onRetry={() => void tokens.refetch()}
        messages={{
          loading: 'Loading token data…',
          empty: 'No token data in this period.',
          failed: couldNotLoad('the token data', tokens.error),
        }}
      />
      <h3 className="tw:mt-6 tw:mb-2 tw:text-sm tw:font-semibold">Heaviest sessions</h3>
      <IndexBody
        columns={topColumns}
        rows={tokens.data?.top_sessions}
        rowKey={(row) => row.session_file}
        state={listState(tokens.isError, tokens.data?.top_sessions)}
        tableClassName="ds-table"
        onRetry={() => void tokens.refetch()}
        messages={{
          loading: 'Loading sessions…',
          empty: 'No sessions in this period.',
          failed: couldNotLoad('the token data', tokens.error),
        }}
      />
      <Lead>
        Cost is estimated from the tokens above at this instance&apos;s configured model prices — a
        guide, not an invoice.
      </Lead>
    </>
  )
}

function eventKey(row: AuditEventRow, index: number): string {
  return row.id ?? `${row.timestamp ?? ''}-${index}`
}

type EventRow = AuditEventRow & { key: string }

const queryColumns: Column<EventRow>[] = [
  { id: 'when', header: 'When', cell: (row) => <Timestamp value={row.timestamp} /> },
  { id: 'what', header: 'What', cell: (row) => <code>{row.action}</code> },
  { id: 'data', header: 'Data', cell: (row) => row.resource ?? '' },
  { id: 'result', header: 'Result', cell: (row) => row.result ?? '' },
  {
    id: 'took',
    header: 'Took (ms)',
    cell: (row) => (row.duration_ms == null ? '' : formatNumber(row.duration_ms)),
  },
]

const syncColumns: Column<EventRow>[] = [
  { id: 'when', header: 'When', cell: (row) => <Timestamp value={row.timestamp} /> },
  { id: 'what', header: 'What', cell: (row) => <code>{row.action}</code> },
  { id: 'client', header: 'Client', cell: (row) => row.client_kind ?? '' },
  { id: 'result', header: 'Result', cell: (row) => row.result ?? '' },
]

function couldNotLoad(what: string, error: unknown): string {
  return `Couldn't load ${what}. ${loadFailureReason(error)}`
}

function listState(isError: boolean, rows: readonly unknown[] | undefined) {
  if (isError) return 'failed' as const
  if (!rows) return 'loading' as const
  return rows.length ? ('ready' as const) : ('empty' as const)
}

function flatten(pages: { rows: AuditEventRow[] }[] | undefined): EventRow[] | undefined {
  return pages
    ?.flatMap((page) => page.rows)
    .map((row, index) => ({ ...row, key: eventKey(row, index) }))
}

function EventsRecord<T extends { rows: AuditEventRow[] }>({
  pages,
  columns,
  empty,
  failed,
  loading,
}: {
  pages: UseInfiniteQueryResult<InfiniteData<T>>
  columns: Column<EventRow>[]
  empty: string
  failed: string
  loading: string
}) {
  const rows = flatten(pages.data?.pages)
  return (
    <IndexBody
      columns={columns}
      rows={rows}
      rowKey={(row) => row.key}
      state={listState(pages.isError && !pages.isFetchNextPageError, rows)}
      tableClassName="ds-table"
      messages={{ loading, empty, failed: couldNotLoad(failed, pages.error) }}
      onRetry={() => void pages.refetch()}
      footer={
        pages.isFetchNextPageError ? (
          <LoadFailed
            what="the older entries"
            query={{ error: pages.error, refetch: () => pages.fetchNextPage() }}
          />
        ) : pages.hasNextPage ? (
          <Pager
            older={{
              pending: pages.isFetchingNextPage,
              onClick: () => void pages.fetchNextPage(),
            }}
          />
        ) : null
      }
    />
  )
}

function QueriesRecord({ api, days }: { api: ApiClient; days: number }) {
  const pages = useInfiniteQuery(queriesPagesQuery(api, days))
  return (
    <>
      <Lead>{`Every query and catalog read logged against your account in the last ${days} days.`}</Lead>
      <EventsRecord
        pages={pages}
        columns={queryColumns}
        loading="Loading data reads…"
        empty="No data reads logged for your account in this period."
        failed="the data reads"
      />
    </>
  )
}

function RatingsRecord({ api }: { api: ApiClient }) {
  const [reporting, setReporting] = useState<Rating | null>(null)
  const [reason, setReason] = useState('')
  const [reported, setReported] = useState<ReadonlySet<string>>(new Set())
  const report = useMutation({
    mutationFn: (row: Rating) =>
      meActivityApi(api).reportRating(row.source, row.thread_id, reason.trim()),
    onSuccess: (_, row) => {
      setReported((prev) => new Set(prev).add(`${row.source}/${row.thread_id}`))
      setReporting(null)
      setReason('')
      toast.success('Report sent.', {
        description: <AppLink href="/me/issues">Follow it in your issues</AppLink>,
      })
    },
    onError: (error) => toast.error(`Could not send the report: ${humanError(error)}`),
  })
  return (
    <>
      <Lead>
        How each of your Claude Code sessions and chats was rated, newest first. This list covers
        every period.
      </Lead>
      <RatingsTable
        queryKey={['me-activity', 'ratings']}
        load={meActivityApi(api).ratings}
        columns={ratingColumns({
          owner: false,
          action: (row) =>
            reported.has(`${row.source}/${row.thread_id}`) ? (
              'Reported'
            ) : (
              <Button
                type="button"
                variant="invisible"
                size="small"
                onClick={() => setReporting(row)}
              >
                Report a wrong rating
              </Button>
            ),
        })}
        empty="None of your sessions or chats has been rated yet."
        searchParam="ratings_q"
        disabledNote={
          <Note tone="neutral" role="status">
            This instance does not rate sessions.
          </Note>
        }
      />
      <ConfirmAction
        open={reporting !== null}
        title="Report a wrong rating"
        body="Administrators with transcript access read the report. It carries the decision, not the scores or the conversation."
        confirmLabel="Send report"
        busyLabel="Sending…"
        busy={report.isPending}
        tone="primary"
        confirmDisabled={reason.trim() === ''}
        onCancel={() => {
          setReporting(null)
          setReason('')
        }}
        onConfirm={() => reporting && report.mutate(reporting)}
      >
        <Textarea
          aria-label="What is wrong"
          value={reason}
          onValueChange={setReason}
          minRows={3}
          maxLength={8000}
        />
      </ConfirmAction>
    </>
  )
}

function SyncRecord({ api, days }: { api: ApiClient; days: number }) {
  const [now] = useState(() => new Date())
  const pages = useInfiniteQuery(syncPagesQuery(api, days))
  const lastPullAt = pages.data?.pages[0]?.last_pull_at
  const lastPull = lastPullAt ? formatTimestamp(lastPullAt, { now }) : 'never'
  return (
    <>
      <Lead>
        {`Every time your workspace pulled data or pushed sessions in the last ${days} days, newest first — 50 at a time. Last pull ever ${lastPull}.`}
      </Lead>
      <EventsRecord
        pages={pages}
        columns={syncColumns}
        loading="Loading sync activity…"
        empty="No syncs in this period."
        failed="the sync activity"
      />
    </>
  )
}

function RecordBody({ ctx }: { ctx: ActivityContext }) {
  const { api, days, view, rhythm, onViewChange } = ctx
  return (
    <>
      <ViewTabs
        views={RECORD_VIEWS.map((id) => ({
          id,
          label: RECORD_LABELS[id],
          href: recordHref(days, id, rhythm),
        }))}
        activeId={view}
        onSelect={(id) => onViewChange(id as RecordView)}
        compact
      />
      {view === 'sessions' ? (
        <SessionsRecord api={api} days={days} offset={ctx.offset} setOffset={ctx.onOffsetChange} />
      ) : null}
      {view === 'ratings' ? <RatingsRecord api={api} /> : null}
      {view === 'tokens' ? <TokensRecord api={api} days={days} /> : null}
      {view === 'queries' ? <QueriesRecord api={api} days={days} /> : null}
      {view === 'sync' ? <SyncRecord api={api} days={days} /> : null}
    </>
  )
}

const skillColumns: Column<ActivitySkills['top_skills'][number]>[] = [
  { id: 'skill', header: 'Skill', cell: (row) => <strong>{row.skill}</strong> },
  { id: 'author', header: 'Author', cell: (row) => row.author },
  {
    id: 'invocations',
    header: 'Invocations',
    cell: (row) => <strong>{formatNumber(row.invocations)}</strong>,
  },
  { id: 'users', header: 'Users', cell: (row) => formatNumber(row.users) },
]

type ContributorRow = ActivitySkills['contributors'][number] & { position: number }

const contributorColumns: Column<ContributorRow>[] = [
  { id: 'author', header: 'Author', cell: (row) => <strong>{row.author}</strong> },
  { id: 'new', header: 'New', cell: (row) => formatNumber(row.new) },
  { id: 'updates', header: 'Updates', cell: (row) => formatNumber(row.updates) },
]

function SearchableRows<T>({
  rows,
  columns,
  rowKey,
  searchText,
  noun,
  param,
}: {
  rows: T[]
  columns: Column<T>[]
  rowKey: (row: T) => string
  searchText: (row: T) => string[]
  noun: { one: string; other: string }
  param: string
}) {
  const { term, setTerm } = useUrlSearchTerm(param)
  const shown = rows.filter((row) => matchesAllTerms(searchText(row), term))
  return (
    <>
      <ListSearch count={rows.length} noun={noun} value={term} onChange={setTerm} />
      <IndexBody
        columns={columns}
        rows={shown}
        rowKey={rowKey}
        state={shown.length === 0 ? 'nothing_found' : 'ready'}
        tableClassName="ds-table"
        onClear={() => setTerm('')}
        messages={{
          loading: `Loading ${noun.other}…`,
          empty: `No ${noun.other} yet.`,
          nothingFound: `No ${noun.other} match.`,
        }}
      />
    </>
  )
}

function skillsSections(skills: ActivitySkills, days: number): DetailSection[] {
  const meta = `What people reach for, who wrote it, and who is adding to the shelf. Everyone in the workspace · last ${days} days`
  if (skills.state === 'unavailable')
    return [
      {
        id: 'skills',
        title: 'Skills',
        meta,
        body: (
          <Note tone="warn" heading="Skills are unavailable right now">
            Something went wrong reading this period&apos;s skill activity. Try again in a moment.
          </Note>
        ),
      },
    ]
  return [
    {
      id: 'skills',
      title: 'Skills used',
      meta,
      body:
        skills.top_skills.length === 0 ? (
          <Note tone="neutral" heading="No skill used by 3 or more people yet">
            {`A skill appears here once at least 3 people have used it in the last ${days} days.`}
          </Note>
        ) : (
          <SearchableRows
            param="skills_q"
            columns={skillColumns}
            rows={skills.top_skills}
            rowKey={(row) => row.skill}
            searchText={(row) => [row.skill, row.author]}
            noun={{ one: 'skill', other: 'skills' }}
          />
        ),
      footer:
        'The top 10 skills by invocations among those at least 3 people used in this period. Author is the store publisher, or the plugin author (else its marketplace) for git marketplaces; "Unknown" when the skill cannot be traced to one.',
    },
    {
      id: 'skill-contribution',
      title: 'Contribution',
      meta: 'New and updated skills per week.',
      body:
        skills.contributors.length === 0 ? (
          <Note tone="neutral" heading="No new or updated skills in this period">
            Publishing a skill to the store, or uploading a new version of one, shows here.
          </Note>
        ) : (
          <>
            <Chart
              label={`Weekly skill contributions in the last ${days} days`}
              kind="bar"
              data={skills.weeks}
              xKey="label"
              stacked
              series={[
                { dataKey: 'new', name: 'New', color: 1 },
                { dataKey: 'updates', name: 'Updates', color: 2 },
              ]}
              empty="No new or updated skills in any week of this period."
            />
            <SearchableRows
              param="contributors_q"
              columns={contributorColumns}
              rows={skills.contributors.map((row, position) => ({ ...row, position }))}
              rowKey={(row) => String(row.position)}
              searchText={(row) => [row.author]}
              noun={{ one: 'contributor', other: 'contributors' }}
            />
          </>
        ),
      footer:
        'Counts approved store items (skills, agents, plugins): new in the week an item was uploaded, updates in the week a new version was uploaded. On the Postgres app-state backend, plugins in git marketplaces count as new in the week a sync first saw them and as an update in each week a sync observed a version change. The first sync after history tracking starts is an import and is not counted; removing and re-adding a plugin does not reset its history. Weeks start on Monday.',
    },
  ]
}

export function activitySections(ctx: ActivityContext): DetailSection[] {
  const summary = ctx.summary.data
  const sections = personalSections(ctx)
  const board = summary?.leaderboard
    ? leaderboardSections(summary.leaderboard, summary.days, summary.upload_only != null)
    : []
  const skills = summary?.skills ? skillsSections(summary.skills, summary.days) : []
  return [
    ...sections,
    ...enterpriseSections(ctx.enterprise),
    ...board,
    ...skills,
    {
      id: 'record',
      title: 'The record behind the numbers',
      meta: `Every session, what it cost, the data it read and your workspace syncs — the last ${ctx.days} days, newest first.`,
      body: <RecordBody ctx={ctx} />,
    },
  ]
}
