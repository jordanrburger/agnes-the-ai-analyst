import {
  FactList,
  IndexBody,
  Note,
  ResourceName,
  StateView,
  Timestamp,
  type Column,
  type DetailSection,
} from '../../patterns'
import { stateAction } from '../../patterns/IndexBody'
import { calendarDay, dayRange } from '../../patterns/moment'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { sentenceWord } from '../../patterns/statusWords'
import type { ClaudeEnterpriseActivity } from './api'
import { LeaderboardPerson } from './leaderboardPerson'

export interface EnterpriseState {
  data?: ClaudeEnterpriseActivity
  failed: boolean
  retry: () => void
}

type Usage = NonNullable<ClaudeEnterpriseActivity['usage']>
type Engagement = NonNullable<ClaudeEnterpriseActivity['engagement']>
type Product = Usage['products'][number]
type Board = NonNullable<Usage['leaderboard']>
type Leader = Board['rows'][number]
type SeatTeam = Board['teams'][number]

const SEAT_TITLE = 'Claude Enterprise (seat)'

const PRODUCT_LABELS: Record<string, string> = {
  chat_cowork_unified: 'Chat and Cowork unified',
  claude_code: 'Claude Code',
  claude_design: 'Claude Design',
  claude_in_chrome: 'Claude in Chrome',
  claude_tag: 'Claude Tag',
  office_agent: 'Office',
}

const METRIC_LABELS: Record<string, string> = {
  chat_messages: 'Chat messages',
  unified_chat_messages: 'Chat messages in Chat and Cowork unified',
  cowork_sessions: 'Cowork sessions',
  unified_cowork_sessions: 'Sessions in Chat and Cowork unified',
  cowork_messages: 'Cowork messages',
  office_messages: 'Office messages',
  design_messages: 'Claude Design messages',
  claude_code_sessions: 'Claude Code sessions (reference)',
  claude_code_commits: 'Claude Code commits (reference)',
  claude_code_pull_requests: 'Claude Code pull requests (reference)',
  claude_code_lines_added: 'Claude Code lines added (reference)',
  claude_code_lines_removed: 'Claude Code lines removed (reference)',
}

function productLabel(product: string | null | undefined): string {
  return product
    ? (PRODUCT_LABELS[product] ?? sentenceWord(product))
    : 'Not attributed to a product'
}

function figure(value: number | null): string {
  return value === null ? 'Not available' : formatNumber(value)
}

function scopeText(scope: { people: number; only_you: boolean }, days: number): string {
  const whose = scope.only_you
    ? 'Your own seat'
    : `${pluralize(scope.people, 'person', 'people')} you can see`
  return scope.people === 0 ? `Last ${days} days` : `${whose} · last ${days} days`
}

const productColumns: Column<Product>[] = [
  {
    id: 'product',
    header: 'Product',
    col: { width: '40%' },
    cell: (row) => (
      <ResourceName
        title={productLabel(row.product)}
        variant="card"
        meta={row.counted_by_otel ? 'Reference' : undefined}
      />
    ),
  },
  { id: 'tokens', header: 'Tokens', cell: (row) => figure(row.tokens) },
  { id: 'requests', header: 'Requests', cell: (row) => figure(row.requests) },
]

function Freshness({ scope }: { scope: Usage | Engagement }) {
  const first = calendarDay(scope.first_day)
  const last = calendarDay(scope.last_day)
  return (
    <>
      {first && last ? `Data covers ${dayRange(first, last)}. ` : null}
      {scope.synced_at ? (
        <>
          Last refreshed <Timestamp value={scope.synced_at} />.
        </>
      ) : null}
    </>
  )
}

function Nothing({ what, days }: { what: string; days: number }) {
  const next =
    days < 90 ? 'Choose a longer range above.' : 'New figures arrive with the daily sync.'
  return (
    <StateView
      state="empty"
      message={`No ${what} in the last ${days} days for the people you can see. ${next}`}
    />
  )
}

function usageSection(usage: Usage, days: number): DetailSection {
  return {
    id: 'claude-enterprise',
    title: SEAT_TITLE,
    meta: `${scopeText(usage, days)}. Counted apart from your other numbers on this page.`,
    body:
      usage.products.length === 0 ? (
        <Nothing what="seat usage" days={days} />
      ) : (
        <>
          <FactList
            layout="grid"
            facts={[
              {
                label: 'Tokens outside Claude Code',
                value: figure(usage.tokens_outside_claude_code),
              },
            ]}
          />
          <IndexBody
            columns={productColumns}
            rows={usage.products}
            rowKey={(row) => row.product ?? 'unattributed'}
            state="ready"
            tableClassName="ds-table"
            messages={{ loading: 'Loading seat usage…', empty: 'No seat usage in this period.' }}
          />
        </>
      ),
    footer: (
      <>
        {usage.products.some((row) => row.counted_by_otel)
          ? 'Claude Code is not part of Tokens outside Claude Code, because session telemetry counts it separately. '
          : null}
        Anthropic can revise figures until about 7 days after a month ends.{' '}
        <Freshness scope={usage} />
      </>
    ),
  }
}

function engagementSection(engagement: Engagement, days: number): DetailSection {
  return {
    id: 'claude-enterprise-activity',
    title: 'Claude Enterprise (seat) activity',
    meta: `${scopeText(engagement, days)}.`,
    body:
      engagement.counts.length === 0 ? (
        <Nothing what="seat activity" days={days} />
      ) : (
        <FactList
          layout="grid"
          facts={engagement.counts.map((count) => ({
            label: METRIC_LABELS[count.metric] ?? count.metric,
            value: figure(count.value),
          }))}
        />
      ),
    footer: (
      <>
        {engagement.counts.some((count) => count.metric.startsWith('claude_code'))
          ? 'Figures marked (reference) are Claude Code, kept apart from your other numbers on this page. '
          : null}
        <Freshness scope={engagement} />
      </>
    ),
  }
}

export function enterpriseSections(state: EnterpriseState): DetailSection[] {
  if (state.failed)
    return [
      {
        id: 'claude-enterprise',
        title: SEAT_TITLE,
        body: (
          <StateView
            state="failed"
            message="Could not load Claude Enterprise usage."
            action={stateAction('failed', undefined, undefined, state.retry)}
          />
        ),
      },
    ]
  const { data } = state
  if (!data) return []
  return [
    ...(data.usage ? [usageSection(data.usage, data.days)] : []),
    ...(data.engagement ? [engagementSection(data.engagement, data.days)] : []),
  ]
}

const leaderColumns: Column<Leader>[] = [
  { id: 'rank', header: 'Rank', cell: (row) => `#${row.rank}` },
  {
    id: 'person',
    header: 'Person',
    cell: (row) => (
      <LeaderboardPerson name={row.display_name} team={row.team_label} isMe={row.is_me} />
    ),
  },
  {
    id: 'tokens',
    header: 'Tokens outside Claude Code',
    cell: (row) => (
      <div>
        <strong>{formatNumber(row.tokens)}</strong>
        <div className="tw:text-sm tw:text-muted-foreground">
          {`Claude Code ${formatNumber(row.claude_code_tokens)}`}
        </div>
      </div>
    ),
  },
  { id: 'requests', header: 'Requests', cell: (row) => formatNumber(row.requests) },
  { id: 'active_days', header: 'Active days', cell: (row) => formatNumber(row.active_days) },
]

const seatTeamColumns: Column<SeatTeam>[] = [
  {
    id: 'team',
    header: 'Team',
    cell: (team) => (
      <div>
        <strong>{team.display_name}</strong>
        <div className="tw:text-sm tw:text-muted-foreground">
          {`${pluralize(team.seat_users, 'seat user', 'seat users')}`}
        </div>
      </div>
    ),
  },
  {
    id: 'tokens',
    header: 'Tokens outside Claude Code',
    cell: (team) => <strong>{formatNumber(team.tokens)}</strong>,
  },
  { id: 'requests', header: 'Requests', cell: (team) => formatNumber(team.requests) },
]

function boardSections(usage: Usage, board: Board, days: number): DetailSection[] {
  const meta = `${scopeText(usage, days)}. Counted apart from the leaderboard above.`
  if (board.rows.length === 0)
    return [
      {
        id: 'claude-enterprise-leaderboard',
        title: `${SEAT_TITLE} leaderboard`,
        meta,
        body: <Nothing what="seat usage" days={days} />,
      },
    ]
  const onBoard = board.rows.some((row) => row.is_me)
  return [
    {
      id: 'claude-enterprise-leaderboard',
      title: `${SEAT_TITLE} leaderboard`,
      meta,
      body: (
        <>
          <h3 className="tw:m-0 tw:mb-1 tw:text-sm tw:font-semibold">
            {board.top_count > 10
              ? `The top 10 · ${board.top_count} people, ties share a rank`
              : 'The top 10'}
          </h3>
          <p className="tw:m-0 tw:mb-3 tw:text-sm tw:text-muted-foreground">
            Ranked by seat tokens outside Claude Code in the selected period, then requests, then
            active days. Ties share a rank.
          </p>
          <IndexBody
            columns={leaderColumns}
            rows={board.rows}
            rowKey={(row) => String(board.rows.indexOf(row))}
            state="ready"
            tableClassName="ds-table"
            messages={{
              loading: 'Loading the seat leaderboard…',
              empty: 'Nobody on the board yet.',
            }}
          />
        </>
      ),
      footer: `Claude Code is shown for reference and left out of the ranking, because session telemetry counts it in the leaderboard above.${onBoard ? '' : ' You are not on this board: it lists the seat users with usage in this period.'}`,
    },
    {
      id: 'claude-enterprise-teams',
      title: `${SEAT_TITLE} by team`,
      meta: 'Teams by seat tokens outside Claude Code in the selected period.',
      body:
        board.teams.length === 0 ? (
          <Note tone="neutral" heading="No teams to compare yet">
            Teams show here once seat users match people in Agnes who belong to a team.
          </Note>
        ) : (
          <IndexBody
            columns={seatTeamColumns}
            rows={board.teams}
            rowKey={(team) => team.name}
            state="ready"
            tableClassName="ds-table"
            messages={{ loading: 'Loading teams…', empty: 'No teams to compare yet.' }}
          />
        ),
      footer:
        board.teams.length === 0
          ? undefined
          : 'A team counts the seat users who have an Agnes account in it. Teams under five people are pooled into Other, as in the leaderboard above.',
    },
  ]
}

export function enterpriseBoardSections(state: EnterpriseState): DetailSection[] {
  const usage = state.data?.usage
  if (state.failed || !usage?.leaderboard) return []
  return boardSections(usage, usage.leaderboard, state.data!.days)
}
