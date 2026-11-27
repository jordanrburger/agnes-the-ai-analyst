import { Badge, Button } from '@keboola/design'
import {
  FactList,
  IndexBody,
  Note,
  StateView,
  Timestamp,
  type Column,
  type DetailSection,
} from '../../patterns'
import { calendarDay, dayDate } from '../../patterns/moment'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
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
  chat: 'Chat',
  chat_cowork_unified: 'Chat and Cowork unified',
  claude_code: 'Claude Code',
  claude_design: 'Claude Design',
  claude_in_chrome: 'Claude in Chrome',
  claude_tag: 'Claude Tag',
  'claude-tag': 'Claude Tag',
  cowork: 'Cowork',
  office_agent: 'Office',
  other: 'Other',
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
}

export function productLabel(product: string | null | undefined): string {
  return product ? (PRODUCT_LABELS[product] ?? product) : 'Not attributed to a product'
}

export function scopeText(scope: { people: number; only_you: boolean }, days: number): string {
  const whose = scope.only_you
    ? 'Your own seat'
    : `${pluralize(scope.people, 'person', 'people')} whose rows you can see`
  return scope.people === 0 ? `Last ${days} days` : `${whose} · last ${days} days`
}

const productColumns: Column<Product>[] = [
  {
    id: 'product',
    header: 'Product',
    cell: (row) => (
      <div className="tw:flex tw:items-center tw:gap-2">
        <strong>{productLabel(row.product)}</strong>
        {row.counted_by_otel ? <Badge color="gray-inverse">Reference</Badge> : null}
      </div>
    ),
  },
  { id: 'tokens', header: 'Tokens', cell: (row) => formatNumber(row.tokens) },
  { id: 'requests', header: 'Requests', cell: (row) => formatNumber(row.requests) },
]

function Freshness({ scope }: { scope: Usage | Engagement }) {
  const first = calendarDay(scope.first_day)
  const last = calendarDay(scope.last_day)
  return (
    <>
      {first && last ? `Data from ${dayDate(first)} to ${dayDate(last)}. ` : null}
      {scope.fetched_at ? (
        <>
          Last refreshed <Timestamp value={scope.fetched_at} />.
        </>
      ) : null}
    </>
  )
}

function Nothing({ days }: { days: number }) {
  return (
    <Note tone="neutral" heading={`Nothing in the last ${days} days`}>
      No rows you can see fall in this period. Choose a longer range, or ask an admin when the table
      last synced.
    </Note>
  )
}

function usageSection(usage: Usage, days: number): DetailSection {
  return {
    id: 'claude-enterprise',
    title: SEAT_TITLE,
    meta: `${scopeText(usage, days)}. Counted apart from your other numbers on this page.`,
    body:
      usage.products.length === 0 ? (
        <Nothing days={days} />
      ) : (
        <>
          <FactList
            layout="grid"
            facts={[
              {
                label: 'Tokens outside Claude Code',
                value: formatNumber(usage.tokens_outside_claude_code),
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
        Claude Code is shown for reference and left out of the total, because session telemetry
        counts it separately. Anthropic can revise figures until about 7 days after a month ends.{' '}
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
        <Nothing days={days} />
      ) : (
        <FactList
          layout="grid"
          facts={engagement.counts.map((count) => ({
            label: METRIC_LABELS[count.metric] ?? count.metric,
            value: formatNumber(count.value),
          }))}
        />
      ),
    footer: <Freshness scope={engagement} />,
  }
}

export function enterpriseSections(state: EnterpriseState | undefined): DetailSection[] {
  if (!state) return []
  if (state.failed)
    return [
      {
        id: 'claude-enterprise',
        title: SEAT_TITLE,
        body: (
          <StateView
            state="failed"
            message="Could not load Claude Enterprise usage."
            action={
              <Button variant="secondary" onClick={state.retry}>
                Try again
              </Button>
            }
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
