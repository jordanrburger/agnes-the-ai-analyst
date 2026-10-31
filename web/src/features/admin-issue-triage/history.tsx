import type { InfiniteData, UseInfiniteQueryResult } from '@tanstack/react-query'
import {
  AppLink,
  DateRangeFilter,
  FacetChips,
  FacetFilter,
  IndexBody,
  LoadMore,
  StateView,
  Timestamp,
  TitleCell,
  dayAfter,
  useFacetMenu,
  type Column,
  type DateRangeValue,
  type DetailSection,
  type Facet,
  type FacetSelection,
} from '../../patterns'
import { moveText } from '../issues/IssueResponderPanel'
import type {
  HistoryFilters,
  ResponderHistory,
  ResponderHistoryMove,
  ResponderHistorySummary,
} from './api'

export const HISTORY_DAYS = 30

export const MOVE_KINDS = [
  'triage',
  'triage_unsure',
  'triage_failed',
  'reassign',
  'withdraw',
  'relink',
  'decline',
  'resolve',
  'support_resolve',
  'support_reopen',
  'support_follow_up',
] as const

const MOVE_KIND_LABELS: Record<string, string> = {
  triage: 'Triaged',
  triage_unsure: 'Triage unsure',
  triage_failed: 'Triage failed',
  reassign: 'Reassigned',
  withdraw: 'Withdrawn from support',
  relink: 'Sent to support again',
  decline: 'Declined by support',
  resolve: 'Resolved',
  support_resolve: 'Resolved in the support tracker',
  support_reopen: 'Reopened in the support tracker',
  support_follow_up: 'Reopened on a follow-up support ticket',
}

const PERIOD_PRESETS = [
  { label: 'Last 7 days', days: 7 },
  { label: 'Last 30 days', days: HISTORY_DAYS },
  { label: 'Last 90 days', days: 90 },
  { label: 'Last 365 days', days: 365 },
]

export interface HistorySearch {
  since?: string
  until?: string
  responder?: string
  move?: string[]
}

export type HistoryQuery = UseInfiniteQueryResult<InfiniteData<ResponderHistory>>

const reportHref = (id: string) => `/admin/issues?report=${encodeURIComponent(id)}`

function dayOf(date: Date): string {
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${date.getFullYear()}-${month}-${day}`
}

function startOf(day: string): string {
  const [year = 0, month = 1, date = 1] = day.split('-').map(Number)
  return new Date(year, month - 1, date).toISOString()
}

export function historyPeriod(search: HistorySearch): DateRangeValue {
  if (search.since && search.until) return { since: search.since, until: search.until }
  const today = new Date()
  const from = new Date(today.getFullYear(), today.getMonth(), today.getDate() - HISTORY_DAYS)
  return { since: dayOf(from), until: dayOf(today) }
}

export function historyFilters(search: HistorySearch): HistoryFilters {
  const period = historyPeriod(search)
  return {
    since: startOf(period.since),
    until: startOf(dayAfter(period.until)),
    responder: search.responder,
    move: search.move ?? [],
  }
}

function count(n: number): string {
  return n === 0 ? '—' : String(n)
}

function responderName(row: { name: string; kind?: string | null }): string {
  return row.kind === 'support_tracker' ? `${row.name} (support tracker)` : row.name
}

function summaryColumns(hrefFor: HistoryHref): Column<ResponderHistorySummary>[] {
  return [
    {
      id: 'responder',
      header: 'Responder',
      cell: (row) => (
        <AppLink href={hrefFor({ responder: row.id, move: undefined })}>
          {responderName(row)}
        </AppLink>
      ),
    },
    { id: 'received', header: 'Received', cell: (row) => count(row.received) },
    { id: 'passed_on', header: 'Passed on', cell: (row) => count(row.passed_on) },
    { id: 'declined', header: 'Declined by support', cell: (row) => count(row.declined) },
    { id: 'withdrawn', header: 'Withdrawn from support', cell: (row) => count(row.withdrawn) },
    { id: 'resolved', header: 'Resolved', cell: (row) => count(row.resolved) },
  ]
}

const MOVE_COLUMNS: Column<ResponderHistoryMove>[] = [
  { id: 'when', header: 'When', cell: (row) => <Timestamp value={row.created_at} /> },
  {
    id: 'report',
    header: 'Report',
    cell: (row) => (
      <TitleCell href={reportHref(row.report_id)} title={`#${row.number} ${row.title}`} />
    ),
  },
  { id: 'move', header: 'What happened', cell: (row) => moveText(row) },
  { id: 'reason', header: 'Reason', cell: (row) => row.reason ?? '—', compact: 'hide' },
]

function facetsFor(responders: ResponderHistorySummary[]): Facet<never>[] {
  const names = Object.fromEntries(responders.map((r) => [r.id, responderName(r)]))
  return [
    {
      key: 'responder',
      label: 'Responder',
      values: () => [],
      single: true,
      options: responders.map((r) => r.id),
      display: (value) => names[value] ?? value,
    },
    {
      key: 'move',
      label: 'Move',
      values: () => [],
      options: MOVE_KINDS,
      display: (value) => MOVE_KIND_LABELS[value] ?? value,
    },
  ]
}

type SetSearch = (patch: Partial<HistorySearch>) => void
type HistoryHref = (patch: Partial<HistorySearch>) => string

function MovesToolbar({
  responders,
  search,
  setSearch,
}: {
  responders: ResponderHistorySummary[]
  search: HistorySearch
  setSearch: SetSearch
}) {
  const menu = useFacetMenu()
  const facets = facetsFor(responders)
  const selection: FacetSelection = {
    responder: search.responder ? [search.responder] : [],
    move: search.move ?? [],
  }
  const onChange = (next: FacetSelection) =>
    setSearch({
      responder: next.responder?.[0],
      move: next.move?.length ? [...next.move] : undefined,
    })
  return (
    <>
      <FacetFilter<never>
        label="Filter moves"
        facets={facets}
        rows={[]}
        selection={selection}
        onChange={onChange}
        menu={menu}
      />
      <FacetChips facets={facets} selection={selection} onChange={onChange} onEdit={menu.openAt} />
    </>
  )
}

function MovesTable({ query, filtered }: { query: HistoryQuery; filtered: boolean }) {
  const pages = query.isPlaceholderData ? [] : (query.data?.pages ?? [])
  const rows = pages.flatMap((page) => page.moves)
  const state =
    query.isPending || query.isPlaceholderData
      ? 'loading'
      : query.isError
        ? 'failed'
        : rows.length > 0
          ? 'ready'
          : filtered
            ? 'nothing_found'
            : 'empty'
  return (
    <>
      <IndexBody<ResponderHistoryMove>
        columns={MOVE_COLUMNS}
        rows={rows}
        rowKey={(row) => row.id}
        state={state}
        tableClassName="ds-table"
        messages={{
          loading: 'Loading moves…',
          empty: 'No report moved in this period.',
          nothingFound: 'No move matches these filters.',
          failed: 'Failed to load responder history.',
        }}
      />
      {rows.length > 0 && (
        <LoadMore
          hasMore={query.hasNextPage}
          busy={query.isFetchingNextPage}
          onLoad={() => void query.fetchNextPage()}
          shown={{ count: rows.length, noun: 'moves' }}
        />
      )}
    </>
  )
}

function SummaryTable({ query, hrefFor }: { query: HistoryQuery; hrefFor: HistoryHref }) {
  const first = query.data?.pages[0]
  if (!first) {
    return query.isError ? (
      <StateView state="failed" message="Failed to load responder history." />
    ) : (
      <StateView state="loading" message="Loading responder history…" />
    )
  }
  return (
    <IndexBody<ResponderHistorySummary>
      columns={summaryColumns(hrefFor)}
      rows={first.responders}
      rowKey={(row) => row.id}
      state={first.responders.length > 0 ? 'ready' : 'empty'}
      tableClassName="ds-table"
      messages={{ loading: 'Loading…', empty: 'The rubric names no responder.' }}
    />
  )
}

export interface HistoryContext {
  query: HistoryQuery
  search: HistorySearch
  setSearch: SetSearch
  hrefFor: HistoryHref
}

export function historySections({
  query,
  search,
  setSearch,
  hrefFor,
}: HistoryContext): DetailSection[] {
  const first = query.isPlaceholderData ? undefined : query.data?.pages[0]
  const responders = query.data?.pages[0]?.responders ?? []
  return [
    {
      id: 'history',
      title: 'Responder history',
      meta: 'Reports each responder received, passed on, had declined or withdrawn, and resolved in the period.',
      actions: (
        <DateRangeFilter
          value={historyPeriod(search)}
          presets={PERIOD_PRESETS}
          onChange={(range) => {
            if (range.since && range.until) setSearch({ since: range.since, until: range.until })
          }}
        />
      ),
      body: <SummaryTable query={query} hrefFor={hrefFor} />,
    },
    {
      id: 'moves',
      title: 'Moves',
      meta: first
        ? `${first.total} ${first.total === 1 ? 'move' : 'moves'} in the period, newest first.`
        : undefined,
      actions: <MovesToolbar responders={responders} search={search} setSearch={setSearch} />,
      body: (
        <MovesTable
          query={query}
          filtered={Boolean(search.responder) || Boolean(search.move?.length)}
        />
      ),
      footer: (
        <>
          Also: <code>agnes admin issue triage-history</code>.
        </>
      ),
    },
  ]
}
