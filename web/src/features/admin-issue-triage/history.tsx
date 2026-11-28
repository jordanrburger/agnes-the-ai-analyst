import type { InfiniteData, UseInfiniteQueryResult } from '@tanstack/react-query'
import {
  AppLink,
  DateRangeFilter,
  DebouncedSearchInput,
  FacetChips,
  FacetFilter,
  IndexBody,
  LoadFailed,
  LoadMore,
  StateView,
  Timestamp,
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
import { MOVE_KIND_LABELS, MoveSentence, moveReason } from '../issues/IssueResponderPanel'
import type {
  HistoryFilters,
  ResponderHistory,
  ResponderHistoryMove,
  ResponderHistorySummary,
} from './api'
import { reportCell, responderName } from './sections'
import { pluralize } from '../../patterns/pluralize'
import { loadFailureReason } from '../../api/errorMessages'

const HISTORY_DAYS = 30

export type MoveKind = HistoryFilters['move'][number]

export function moveKinds(raw: unknown): MoveKind[] | undefined {
  const values: unknown[] = Array.isArray(raw) ? raw : [raw]
  const kinds = MOVE_KINDS.filter((kind) => values.includes(kind))
  return kinds.length > 0 ? kinds : undefined
}

const MOVE_KINDS: readonly MoveKind[] = [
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
  'duplicate',
  'duplicate_received',
  'await_reporter',
  'await_undone',
  'reporter_replied',
  'answer_routed',
  'answer_solved',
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

type HistoryResult = UseInfiniteQueryResult<InfiniteData<ResponderHistory>>

function startOf(day: string): string {
  return (parseDay(day) ?? new Date()).toISOString()
}

function historyPeriod(search: HistorySearch): DateRangeValue {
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
    cell: (row) => reportCell(row.report_id, row.number, row.title),
  },
  {
    id: 'move',
    header: 'What happened',
    cell: (row) => <MoveSentence move={row} />,
  },
  { id: 'reason', header: 'Reason', cell: (row) => moveReason(row) ?? '—', compact: 'hide' },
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
      move: moveKinds(next.move),
    })
  return (
    <>
      <DebouncedSearchInput
        q={search.q}
        label="Search moves"
        placeholder="Search report titles or #number"
        onCommit={(q) => setSearch({ q: q || undefined })}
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

function MovesTable({ query, filtered }: { query: HistoryResult; filtered: boolean }) {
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
          failed: `Couldn't load the responder history. ${loadFailureReason(query.error)}`,
        }}
        onRetry={() => void query.refetch()}
      />
      {rows.length > 0 && !query.isFetchNextPageError && (
        <LoadMore
          hasMore={query.hasNextPage}
          busy={query.isFetchingNextPage}
          onLoad={() => void query.fetchNextPage()}
          shown={{ count: rows.length, noun: 'moves' }}
        />
      )}
      {rows.length > 0 && query.isFetchNextPageError && (
        <LoadFailed
          what="more moves"
          query={{ error: query.error, refetch: () => query.fetchNextPage() }}
        />
      )}
    </>
  )
}

function samePeriod(page: ResponderHistory, filters: HistoryFilters): boolean {
  return (
    Date.parse(page.since) === Date.parse(filters.since) &&
    Date.parse(page.until) === Date.parse(filters.until)
  )
}

function SummaryTable({
  query,
  filters,
  hrefFor,
}: {
  query: HistoryResult
  filters: HistoryFilters
  hrefFor: HistoryHref
}) {
  const first = query.data?.pages[0]
  const stale = first !== undefined && !samePeriod(first, filters)
  if (!first || stale) {
    return query.isError ? (
      <LoadFailed what="the responder history" query={query} />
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

interface HistoryContext {
  query: HistoryResult
  search: HistorySearch
  filters: HistoryFilters
  setSearch: SetSearch
  hrefFor: HistoryHref
}

export function historySections({
  query,
  search,
  filters,
  setSearch,
  hrefFor,
}: HistoryContext): DetailSection[] {
  const page = query.data?.pages[0]
  const total = page?.total ?? 0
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
      body: <SummaryTable query={query} filters={filters} hrefFor={hrefFor} />,
    },
    {
      id: 'moves',
      title: 'Moves',
      meta:
        page && !query.isPlaceholderData
          ? `${pluralize(total, MOVES.one, MOVES.other)} ${filtered ? 'match' : 'in the period'}, newest first.`
          : undefined,
      actions:
        filtered || total > 0 ? (
          <MovesToolbar responders={page?.responders ?? []} search={search} setSearch={setSearch} />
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
