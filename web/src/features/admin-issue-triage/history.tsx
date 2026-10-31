import type { InfiniteData, UseInfiniteQueryResult } from '@tanstack/react-query'
import {
  AppLink,
  DateRangeFilter,
  FacetChips,
  FacetFilter,
  IndexBody,
  ListSearch,
  LoadMore,
  StateView,
  Timestamp,
  TitleCell,
  dayAfter,
  lastDays,
  parseDay,
  useFacetMenu,
  type Column,
  type DateRangeValue,
  type DetailSection,
  type Facet,
  type FacetSelection,
} from '../../patterns'
import { MOVE_KIND_LABELS, moveText } from '../issues/IssueResponderPanel'
import type {
  HistoryFilters,
  ResponderHistory,
  ResponderHistoryMove,
  ResponderHistorySummary,
} from './api'

export const HISTORY_DAYS = 30

export type MoveKind = HistoryFilters['move'][number]

export function moveKinds(values: readonly unknown[]): MoveKind[] {
  return MOVE_KINDS.filter((kind) => values.includes(kind))
}

export const MOVE_KINDS: readonly MoveKind[] = [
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
]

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
  move?: MoveKind[]
  q?: string
}

export type HistoryQuery = UseInfiniteQueryResult<InfiniteData<ResponderHistory>>

const reportHref = (id: string) => `/admin/issues?report=${encodeURIComponent(id)}`

function startOf(day: string): string {
  return (parseDay(day) ?? new Date()).toISOString()
}

export function historyPeriod(search: HistorySearch): DateRangeValue {
  if (search.since && search.until) return { since: search.since, until: search.until }
  return lastDays(HISTORY_DAYS)
}

export function historyFilters(search: HistorySearch): HistoryFilters {
  const period = historyPeriod(search)
  return {
    since: startOf(period.since),
    until: startOf(dayAfter(period.until)),
    responder: search.responder,
    move: search.move ?? [],
    q: search.q?.trim() || undefined,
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

const MOVES = { one: 'move', other: 'moves' }

function isFiltered(search: HistorySearch): boolean {
  return Boolean(search.responder || search.move?.length || search.q?.trim())
}

type SetSearch = (patch: Partial<HistorySearch>) => void
type HistoryHref = (patch: Partial<HistorySearch>) => string

function MovesToolbar({
  responders,
  search,
  setSearch,
  total,
}: {
  responders: ResponderHistorySummary[]
  search: HistorySearch
  setSearch: SetSearch
  total: number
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
      move: next.move?.length ? moveKinds(next.move) : undefined,
    })
  return (
    <>
      <ListSearch
        count={total}
        noun={MOVES}
        value={search.q ?? ''}
        onChange={(q) => setSearch({ q: q || undefined })}
        placeholder="Search report titles or #number"
      />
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
      : rows.length > 0
        ? 'ready'
        : query.isError
          ? 'failed'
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
      {rows.length > 0 && query.isFetchNextPageError && (
        <StateView state="failed" message="Failed to load more moves. Try Load more again." />
      )}
    </>
  )
}

function SummaryTable({
  query,
  since,
  hrefFor,
}: {
  query: HistoryQuery
  since: string
  hrefFor: HistoryHref
}) {
  const first = query.data?.pages[0]
  const stale = first !== undefined && Date.parse(first.since) !== Date.parse(since)
  if (!first || stale) {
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
  const shown = query.data?.pages[0]
  const responders = shown?.responders ?? []
  const filtered = isFiltered(search)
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
      body: <SummaryTable query={query} since={historyFilters(search).since} hrefFor={hrefFor} />,
    },
    {
      id: 'moves',
      title: 'Moves',
      meta: first
        ? `${first.total ?? 0} ${first.total === 1 ? MOVES.one : MOVES.other} ${filtered ? 'match' : 'in the period'}, newest first.`
        : undefined,
      actions:
        filtered || (shown?.total ?? 0) > 0 ? (
          <MovesToolbar
            responders={responders}
            search={search}
            setSearch={setSearch}
            total={shown?.total ?? 0}
          />
        ) : undefined,
      body: <MovesTable query={query} filtered={filtered} />,
      footer: (
        <>
          Also: <code>agnes admin issue triage-history</code>.
        </>
      ),
    },
  ]
}
