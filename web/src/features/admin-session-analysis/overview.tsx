import { Badge } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import {
  DisplayMenu,
  IndexBody,
  InfoTip,
  KpiTiles,
  ListSearch,
  Note,
  StateView,
  matchesAllTerms,
  type Column,
  type KpiTile,
  formatAbsolute,
} from '../../patterns'
import {
  UNPLACED,
  UNPLACED_LABEL,
  type CategoryRow,
  type Corpus,
  type FailureTypeRow,
  type SentimentRow,
  type SessionAnalysisApi,
  type SourceRow,
  type StartedByRow,
  type Summary,
  type TaxonomyAvailability,
  type ThemeRow,
  type ToolUsageRow,
} from './api'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import {
  MIN_RATE_COUNT,
  fmtMoney,
  fmtN,
  fmtTokens,
  failureLabel,
  pct,
  rateCounts,
  rateText,
  rateValue,
  sentimentLabel,
  sourceLabel,
  STARTED_BY_LABELS,
  toolLabel,
} from './format'

function SuccessFootnote({ summary }: { summary: Summary }) {
  const counts = rateCounts(summary.succeeded, summary.total)
  if (!summary.total) return <>{counts}</>
  return (
    <>
      {`${counts} · ${rateValue(summary.verdict_only, summary.total)} model opinion only `}
      <InfoTip label="What model opinion only means">
        {`${fmtN(summary.verdict_only)} of ${pluralize(summary.total, 'verdict', 'verdicts')}: the model's reading of the conversation alone, with no feedback, outcome or recorded error to back it up. Treat the rate as an estimate.`}
      </InfoTip>
    </>
  )
}

function notCountedFootnote(summary: Summary): string {
  const parts = [
    summary.probes ? `${fmtN(summary.probes)} probe & test` : '',
    summary.correct_refusals
      ? pluralize(summary.correct_refusals, 'Correct Refusal', 'Correct Refusals')
      : '',
  ].filter(Boolean)
  return parts.length ? `conversations · ${parts.join(', ')} not counted` : 'conversations'
}

export function headlineTiles(summary: Summary): KpiTile[] {
  return [
    {
      label: 'Analyzed',
      value: fmtN(summary.total),
      footnote: notCountedFootnote(summary),
    },
    {
      label: 'Success rate',
      value: rateValue(summary.succeeded, summary.total),
      footnote: <SuccessFootnote summary={summary} />,
    },
    {
      label: 'Technical',
      value: fmtN(summary.technical_failures),
      footnote: 'our plumbing broke',
    },
    {
      label: 'Behavioral',
      value: fmtN(summary.behavioral_failures),
      footnote: 'we answered badly',
    },
  ]
}

type BrainUse = NonNullable<Summary['brain_use']>

const BRAIN_KIND_LABELS: Record<BrainUse['by_kind'][number]['kind'], string> = {
  metric: 'Metrics',
  glossary: 'Glossary terms',
  memory: 'Memory Items',
}

function BrainKindsTip({ brainUse }: { brainUse: BrainUse }) {
  if (brainUse.by_kind.length === 0) return null
  return (
    <InfoTip label="Used and accepted by kind of definition">
      {brainUse.by_kind
        .map(
          (row) =>
            `${BRAIN_KIND_LABELS[row.kind]}: ${rateText(row.used_and_accepted, row.with_definition)}`,
        )
        .join(' · ')}
    </InfoTip>
  )
}

export function BrainUseTiles({ brainUse }: { brainUse: BrainUse }) {
  if (brainUse.analysed === 0)
    return (
      <StateView
        state="empty"
        message="No conversation in this window was analyzed while Brain definitions were measured. Conversations analyzed from now on are counted."
      />
    )
  return (
    <KpiTiles
      label="Brain definitions"
      columns={3}
      tiles={[
        {
          label: 'Used and accepted',
          value: rateValue(brainUse.used_and_accepted, brainUse.with_definition),
          footnote: (
            <>
              {`${rateCounts(brainUse.used_and_accepted, brainUse.with_definition)} `}
              <InfoTip label="What used and accepted means">
                {
                  "Of the conversations where a Brain definition applied (a metric or glossary term the agent looked up, or an organizational Memory Item it found or was given), the share where the answer used one with no problem shown, the task succeeded and the person did not react negatively. Use is the analysis model's reading of the conversation: treat it as an estimate."
                }
              </InfoTip>
            </>
          ),
        },
        {
          label: 'With a definition',
          value: fmtN(brainUse.with_definition),
          footnote: (
            <>
              {`of ${pluralize(brainUse.analysed, 'conversation', 'conversations')} `}
              <BrainKindsTip brainUse={brainUse} />
            </>
          ),
        },
        {
          label: 'Definition had a problem',
          value: fmtN(brainUse.with_problem),
          footnote: (
            <>
              {'corrected, wrong or incomplete '}
              <InfoTip label="What a problem means">
                {
                  'The person corrected the definition, the conversation showed it was wrong or out of date, or it was silent about something the answer needed.'
                }
              </InfoTip>
            </>
          ),
        },
      ]}
    />
  )
}

export function TrendTiles({ summary }: { summary: Summary }) {
  if (summary.by_day.length === 0)
    return <StateView state="empty" message="No conversations in this window." />
  const data = summary.by_day.map((day) => ({
    label: formatAbsolute(day.day, { dateOnly: true }),
    total: day.total,
    ...(day.total >= MIN_RATE_COUNT ? { rate: pct(day.succeeded, day.total) } : {}),
  }))
  const last = summary.by_day[summary.by_day.length - 1]!
  const lastDay = formatAbsolute(last.day, { dateOnly: true })
  const total = summary.by_day.reduce((sum, day) => sum + day.total, 0)
  const succeeded = summary.by_day.reduce((sum, day) => sum + day.succeeded, 0)
  return (
    <KpiTiles
      label="Daily trends"
      columns={2}
      tiles={[
        {
          label: 'Conversations analyzed / day',
          value: formatNumber(total / summary.days, { digits: 1, fixed: true }),
          footnote: `average over ${fmtN(summary.days)} days · ${lastDay}: ${fmtN(last.total)}`,
          spark: { data, xKey: 'label', dataKey: 'total', name: 'Conversations' },
        },
        {
          label: 'Success rate',
          value: rateValue(succeeded, total),
          footnote: `${rateCounts(succeeded, total)} over ${fmtN(summary.days)} days · ${lastDay}: ${rateText(last.succeeded, last.total)}`,
          spark: { data, xKey: 'label', dataKey: 'rate', name: 'Success rate' },
        },
      ]}
    />
  )
}

export const CATEGORY_ORDERINGS = [
  { value: 'total', label: 'Most conversations' },
  { value: 'rate_low', label: 'Lowest success first' },
  { value: 'rate_high', label: 'Highest success first' },
  { value: 'tokens', label: 'Most tokens' },
  { value: 'cost', label: 'Highest cost' },
  { value: 'tool_errors', label: 'Most tool errors' },
  { value: 'name', label: 'Name' },
] as const

export type CategoryOrdering = (typeof CATEGORY_ORDERINGS)[number]['value']

function rateOf(row: ThemeRow): number {
  return pct(row.succeeded, row.total)
}

function categoryName(row: CategoryRow): string {
  return row.category_name ?? UNPLACED_LABEL
}

function themeName(row: ThemeRow): string {
  return row.theme_name ?? UNPLACED_LABEL
}

function sortCategories(rows: CategoryRow[], ordering: CategoryOrdering): CategoryRow[] {
  const by: Record<CategoryOrdering, (a: CategoryRow, b: CategoryRow) => number> = {
    total: (a, b) => b.total - a.total,
    rate_low: (a, b) => rateOf(a) - rateOf(b),
    rate_high: (a, b) => rateOf(b) - rateOf(a),
    tokens: (a, b) => b.tokens - a.tokens,
    cost: (a, b) => b.cost - a.cost,
    tool_errors: (a, b) => b.tool_errors - a.tool_errors,
    name: (a, b) => categoryName(a).localeCompare(categoryName(b)),
  }
  return rows.slice().sort(by[ordering])
}

export function SuccessCell({ succeeded, total }: { succeeded: number; total: number }) {
  const rate = pct(succeeded, total)
  if (total < MIN_RATE_COUNT || rate >= 40) return <>{rateText(succeeded, total)}</>
  return (
    <>
      <Badge variant="pill" color="orange-inverse">
        {`${rate}%`}
      </Badge>
      {` · ${rateCounts(succeeded, total)}`}
    </>
  )
}

const CATEGORY_COLUMNS: Column<CategoryRow>[] = [
  { id: 'category', header: 'Category', cell: categoryName },
  { id: 'theme', header: 'Theme', cell: (row) => (row.category_id ? themeName(row) : '—') },
  { id: 'total', header: 'Conversations', cell: (row) => fmtN(row.total) },
  {
    id: 'rate',
    header: 'Success',
    cell: (row) => <SuccessCell succeeded={row.succeeded} total={row.total} />,
  },
  { id: 'tokens', header: 'Tokens', cell: (row) => fmtTokens(row.tokens) },
  { id: 'cost', header: 'Cost', cell: (row) => fmtMoney(row.cost) },
  {
    id: 'tool_errors',
    header: 'Tool errors',
    cell: (row) => (row.tool_errors ? fmtN(row.tool_errors) : '—'),
  },
]

export function categoryKey(row: CategoryRow): string {
  return row.category_id ?? UNPLACED
}

export const NO_CATEGORIES = 'No Conversation Categories yet'

function sentence(text: string | null | undefined): string {
  if (!text) return ''
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}.`
}

export function CategoriesUnavailable({
  taxonomy,
  analysisOn,
  clusteringOn,
}: {
  taxonomy: TaxonomyAvailability
  analysisOn: boolean
  clusteringOn: boolean
}) {
  if (!analysisOn) return <StateView state="empty" message={`${NO_CATEGORIES}.`} />
  return (
    <Note
      tone="neutral"
      heading={NO_CATEGORIES}
      action={
        clusteringOn
          ? undefined
          : { label: 'Configure', href: '/admin/server-config#session_analysis' }
      }
    >
      {clusteringOn
        ? `${sentence(taxonomy.reason)} Refit topics in the Topics section to start one.`
        : sentence(taxonomy.reason)}
    </Note>
  )
}

export function ThemesTable({
  rows,
  selectedId = null,
  onOpen,
}: {
  rows: ThemeRow[]
  selectedId?: string | null
  onOpen?: (themeId: string) => void
}) {
  const total = rows.reduce((sum, row) => sum + row.total, 0)
  return (
    <IndexBody<ThemeRow>
      columns={[
        { id: 'theme', header: 'Theme', cell: themeName },
        { id: 'total', header: 'Conversations', cell: (row) => fmtN(row.total) },
        { id: 'share', header: 'Share', cell: (row) => `${pct(row.total, total)}%` },
        {
          id: 'rate',
          header: 'Success',
          cell: (row) => <SuccessCell succeeded={row.succeeded} total={row.total} />,
        },
      ]}
      rows={rows}
      rowKey={(row) => row.theme_id ?? UNPLACED}
      selectedKey={selectedId}
      state={rows.length === 0 ? 'empty' : 'ready'}
      tableClassName="ds-table"
      onRowActivate={onOpen ? (row) => onOpen(row.theme_id ?? UNPLACED) : undefined}
      messages={{ loading: 'Loading themes…', empty: 'No conversations analyzed yet.' }}
    />
  )
}

export function CategoriesTable({
  rows,
  term,
  ordering,
  onOpen,
}: {
  rows: CategoryRow[]
  term: string
  ordering: CategoryOrdering
  onOpen: (category: string) => void
}) {
  const shown = sortCategories(
    rows.filter((row) => matchesAllTerms([categoryName(row), themeName(row)].join(' '), term)),
    ordering,
  )
  return (
    <IndexBody<CategoryRow>
      columns={CATEGORY_COLUMNS}
      rows={shown}
      rowKey={categoryKey}
      state={rows.length === 0 ? 'empty' : shown.length === 0 ? 'nothing_found' : 'ready'}
      tableClassName="ds-table"
      onRowActivate={(row) => onOpen(categoryKey(row))}
      messages={{
        loading: 'Loading categories…',
        empty: 'No conversations analyzed yet.',
        nothingFound: 'No categories match.',
      }}
    />
  )
}

export function categoryActions({
  rows,
  term,
  setTerm,
  ordering,
  setOrdering,
}: {
  rows: CategoryRow[]
  term: string
  setTerm: (term: string) => void
  ordering: CategoryOrdering
  setOrdering: (ordering: CategoryOrdering) => void
}): ReactNode {
  if (rows.length === 0) return undefined
  return (
    <>
      <ListSearch
        count={rows.length}
        noun={{ one: 'category', other: 'categories' }}
        value={term}
        onChange={setTerm}
      />
      <DisplayMenu
        ordering={{
          items: CATEGORY_ORDERINGS,
          value: ordering,
          onChange: (next) => setOrdering(next as CategoryOrdering),
        }}
        changed={ordering !== 'total'}
        onReset={() => setOrdering('total')}
      />
    </>
  )
}

export function toolErrorFooter(rows: CategoryRow[]): string | undefined {
  const errors = rows.reduce((sum, row) => sum + row.tool_errors, 0)
  return errors
    ? `${pluralize(errors, 'tool error', 'tool errors')} across all categories.`
    : undefined
}

interface CountRow {
  name: string
  total: number
  hint?: string
  value?: string | null
}

function countColumns(label: string, totalOfAll: number, share: boolean): Column<CountRow>[] {
  const columns: Column<CountRow>[] = [
    {
      id: 'name',
      header: label,
      cell: (row) => (row.hint ? <span title={row.hint}>{row.name}</span> : row.name),
    },
    { id: 'total', header: 'Count', cell: (row) => fmtN(row.total) },
    { id: 'share', header: 'Share', cell: (row) => `${pct(row.total, totalOfAll)}%` },
  ]
  return share ? columns : columns.filter((column) => column.id !== 'share')
}

function CountTable({
  label,
  rows,
  empty,
  share = true,
  onOpen,
}: {
  label: string
  rows: CountRow[]
  empty: string
  share?: boolean
  onOpen?: (value: string) => void
}) {
  const total = rows.reduce((sum, row) => sum + row.total, 0)
  return (
    <IndexBody<CountRow>
      columns={countColumns(label, total, share)}
      rows={rows}
      rowKey={(row) => row.hint ?? row.name}
      state={rows.length === 0 ? 'empty' : 'ready'}
      tableClassName="ds-table"
      onRowActivate={onOpen ? (row) => row.value && onOpen(row.value) : undefined}
      messages={{ loading: 'Loading…', empty }}
    />
  )
}

export function FailureTable({
  rows,
  onOpen,
}: {
  rows: FailureTypeRow[]
  onOpen: (failure: string) => void
}) {
  return (
    <CountTable
      label="Failure type"
      empty="No failures in this window."
      onOpen={onOpen}
      rows={rows.map((row) => ({
        name: failureLabel(row.failure_type),
        total: row.total,
        value: row.failure_type,
      }))}
    />
  )
}

export function SentimentTable({
  rows,
  onOpen,
}: {
  rows: SentimentRow[]
  onOpen: (sentiment: string) => void
}) {
  return (
    <CountTable
      label="Sentiment"
      empty="No data yet."
      onOpen={onOpen}
      rows={rows.map((row) => ({
        name: sentimentLabel(row.user_sentiment),
        total: row.total,
        value: row.user_sentiment,
      }))}
    />
  )
}

const SOURCE_COLUMNS: Column<SourceRow>[] = [
  { id: 'source', header: 'Source', cell: (row) => sourceLabel(row.source) },
  { id: 'total', header: 'Total', cell: (row) => fmtN(row.total) },
  {
    id: 'rate',
    header: 'Success',
    cell: (row) => <SuccessCell succeeded={row.succeeded} total={row.total} />,
  },
]

export function SourceTable({ rows }: { rows: SourceRow[] }) {
  return (
    <IndexBody<SourceRow>
      columns={SOURCE_COLUMNS}
      rows={rows}
      rowKey={(row) => row.source ?? UNPLACED}
      state={rows.length === 0 ? 'empty' : 'ready'}
      tableClassName="ds-table"
      messages={{ loading: 'Loading sources…', empty: 'No data yet.' }}
    />
  )
}

const STARTED_BY_COLUMNS: Column<StartedByRow>[] = [
  {
    id: 'started_by',
    header: 'Started by',
    cell: (row) => STARTED_BY_LABELS[row.started_by],
  },
  { id: 'total', header: 'Total', cell: (row) => fmtN(row.total) },
  {
    id: 'rate',
    header: 'Success',
    cell: (row) => <SuccessCell succeeded={row.succeeded} total={row.total} />,
  },
]

export function StartedByTable({ rows }: { rows: StartedByRow[] }) {
  return (
    <IndexBody<StartedByRow>
      columns={STARTED_BY_COLUMNS}
      rows={rows}
      rowKey={(row) => row.started_by}
      state={rows.length === 0 ? 'empty' : 'ready'}
      tableClassName="ds-table"
      messages={{ loading: 'Loading…', empty: 'No data yet.' }}
    />
  )
}

export function ToolsTable({
  client,
  days,
  corpus,
}: {
  client: SessionAnalysisApi
  days: number
  corpus: Corpus
}) {
  const query = useQuery({
    queryKey: ['admin-session-analysis', 'tools', days, corpus],
    queryFn: () => client.tools(days, corpus),
  })
  if (query.isPending) return <StateView state="loading" message="Loading tools…" />
  if (query.isError) return <StateView state="failed" message="Failed to load tools." />
  return (
    <CountTable
      label="Tool"
      share={false}
      empty="No tool calls recorded."
      rows={query.data.map((row: ToolUsageRow) => ({
        name: toolLabel(row.tool),
        total: row.calls,
        hint: row.tool ?? undefined,
      }))}
    />
  )
}
