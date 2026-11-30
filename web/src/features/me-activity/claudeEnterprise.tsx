import {
  FactList,
  IndexBody,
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

export interface EnterpriseState {
  data?: ClaudeEnterpriseActivity
  failed: boolean
  retry: () => void
}

type Usage = NonNullable<ClaudeEnterpriseActivity['usage']>
type Engagement = NonNullable<ClaudeEnterpriseActivity['engagement']>
type Product = Usage['products'][number]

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
