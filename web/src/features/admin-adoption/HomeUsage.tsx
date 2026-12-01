import { keepPreviousData, useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  IndexBody,
  KpiTiles,
  IndexSection,
  LoadFailed,
  StateView,
  Timestamp,
  formatNumber,
  formatPercent,
  pluralize,
  type Column,
  type KpiTile,
} from '../../patterns'
import type { HomeKind } from '../dashboard/homeEvents'
import {
  adoptionApi,
  type AdoptionHome,
  type AdoptionHomeKind,
  type AdoptionHomePerson,
  type AdoptionWindow,
} from './api'
import { personLabel } from '../../patterns/personLabel'

export const KIND_WORDS: Record<Exclude<HomeKind, 'other'>, string> = {
  access: 'access request',
  agent: 'agent',
  approval: 'approval',
  artifact: 'artifact',
  check: 'check',
  finding: 'finding',
  meeting: 'meeting',
  mention: 'mention',
  metric: 'metric',
  question: 'question',
  review: 'review',
  signal: 'signal',
  task: 'task',
  usage: 'usage',
}

const NUMBER_SOURCES: Record<string, string> = {
  artifact: 'from an artifact',
  metric: 'from a metric',
  usage: 'from usage numbers',
  check: 'from a check',
}

export function homeItemLabel(row: Pick<AdoptionHomeKind, 'item' | 'kind'>): string {
  if (row.item === 'number') {
    const source = row.kind ? NUMBER_SOURCES[row.kind] : undefined
    return source ? `Number ${source}` : 'Number'
  }
  const kind = row.kind ? (KIND_WORDS[row.kind as keyof typeof KIND_WORDS] ?? 'other') : undefined
  return kind ? `Waiting on you: ${kind}` : 'Waiting on you'
}

export function homeTiles(home: AdoptionHome): KpiTile[] {
  const opened = (item: AdoptionHomeKind['item']) =>
    home.kinds.filter((row) => row.item === item).reduce((sum, row) => sum + row.opens, 0)
  return [
    {
      label: 'Opened Home',
      value: formatNumber(home.people),
      footnote: pluralize(home.visits, 'visit'),
    },
    {
      label: 'Opened something from it',
      value: formatNumber(home.acted_people),
      footnote:
        home.people > 0
          ? `${formatPercent(home.acted_people / home.people)} of those who opened Home`
          : 'a number or a waiting item',
    },
    {
      label: 'Items opened from Home',
      value: formatNumber(home.opens),
      footnote: `${pluralize(opened('number'), 'number')} · ${pluralize(opened('needs_you'), 'waiting item')}`,
    },
    {
      label: 'Numbers pinned',
      value: formatNumber(home.pins_added),
      footnote: `${formatNumber(home.pins_removed)} unpinned`,
    },
  ]
}

const DELETED = personLabel({ deleted: true })

function Person({ row }: { row: AdoptionHomePerson }) {
  if (!row.email) return <span className="tw:text-muted-foreground">{DELETED}</span>
  const named = row.name && row.name !== row.email
  const label = (
    <span className="tw:flex tw:flex-col">
      <strong>{named ? row.name : row.email}</strong>
      {named && <small className="tw:text-muted-foreground">{row.email}</small>}
    </span>
  )
  return row.user_id ? (
    <AppLink href={`/admin/adoption/users/${row.user_id}`}>{label}</AppLink>
  ) : (
    label
  )
}

const PERSON_COLUMNS: Column<AdoptionHomePerson>[] = [
  { id: 'person', header: 'Person', cell: (row) => <Person row={row} /> },
  { id: 'days', header: 'Days on Home', cell: (row) => formatNumber(row.days) },
  { id: 'visits', header: 'Visits', cell: (row) => formatNumber(row.visits) },
  { id: 'opens', header: 'Items opened', cell: (row) => formatNumber(row.opens) },
  { id: 'last', header: 'Last on Home', cell: (row) => <Timestamp value={row.last_seen} /> },
]

const KIND_COLUMNS: Column<AdoptionHomeKind>[] = [
  { id: 'what', header: 'Item', cell: (row) => homeItemLabel(row) },
  { id: 'opens', header: 'Times opened', cell: (row) => formatNumber(row.opens) },
  { id: 'people', header: 'People', cell: (row) => formatNumber(row.people) },
]

const TABLE_MESSAGES = {
  loading: 'Loading…',
  empty: 'Nothing in this window.',
  nothingFound: 'Nothing matches.',
  failed: 'Failed to load.',
}

const TURN_ON = (
  <AppLink href="/admin/server-config">Turn on product events in Instance settings</AppLink>
)

export interface HomeSearch {
  term: string
  setTerm: (term: string) => void
  committed: string
}

function HomePeople({ home, search }: { home: AdoptionHome; search: HomeSearch }) {
  const q = search.committed.trim()
  return (
    <IndexSection<AdoptionHomePerson>
      title="People on Home"
      headless
      query={{ data: home.persons, isPending: false, isError: false, error: null }}
      search={{
        server: true,
        label: 'Search people',
        placeholder: `Search ${pluralize(home.people, 'person', 'people')}`,
        value: search.term,
        onChange: search.setTerm,
        fetchedFor: q,
      }}
      body={{
        columns: PERSON_COLUMNS,
        rowKey: (row) => row.user_id ?? `${row.last_seen}:${row.visits}:${row.opens}`,
        tableClassName: 'ds-table',
        messages: { ...TABLE_MESSAGES, nothingFound: `Nobody matches “${q}”` },
        footer: home.persons_truncated ? (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            Showing the {formatNumber(home.persons.length)} people who used Home most. Search to
            find someone else.
          </p>
        ) : undefined,
      }}
    />
  )
}

export function HomeUsage({
  api,
  window,
  search,
}: {
  api: ApiClient
  window: AdoptionWindow
  search: HomeSearch
}) {
  const q = search.committed.trim()
  const query = useQuery({
    queryKey: ['admin-adoption', 'home', window, q],
    queryFn: () => adoptionApi(api).home(window, q),
    placeholderData: keepPreviousData,
  })
  if (query.isPending) return <StateView state="loading" message="Loading Home usage…" />
  if (query.isError) return <LoadFailed what="Home usage" query={query} />
  const home = query.data
  if (!home.available)
    return <StateView state="empty" message="Home usage needs an instance that runs on Postgres." />
  const nothing = home.visits === 0 && home.opens === 0 && home.pins_added + home.pins_removed === 0
  if (nothing)
    return home.recording ? (
      <StateView state="empty" message="Nobody opened Home in this window." />
    ) : (
      <StateView
        state="empty"
        message="Home usage is counted only while product events are on."
        action={TURN_ON}
      />
    )
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {!home.recording && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Product events are off, so new visits aren’t counted. {TURN_ON}
        </p>
      )}
      <KpiTiles label="Home usage in the selected window" tiles={homeTiles(home)} columns={4} />
      {(home.persons.length > 0 || q) && <HomePeople home={home} search={search} />}
      {home.kinds.length > 0 && (
        <IndexBody<AdoptionHomeKind>
          columns={KIND_COLUMNS}
          rows={home.kinds}
          rowKey={(row) => `${row.item}:${row.kind ?? ''}`}
          state="ready"
          tableClassName="ds-table"
          messages={TABLE_MESSAGES}
        />
      )}
    </div>
  )
}
