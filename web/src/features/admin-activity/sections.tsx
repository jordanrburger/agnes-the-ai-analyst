import { Button } from '@keboola/design'
import { keepPreviousData, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  CodeBlock,
  FacetChips,
  FacetFilter,
  FactList,
  IndexBody,
  KpiTiles,
  ListSearch,
  LoadFailed,
  LoadMore,
  SidePanel,
  StatusMark,
  TimeRange,
  Timestamp,
  useFacetMenu,
  type Column,
  type DetailSection,
  type Facet,
  type FacetSelection,
  type KpiTile,
  type TimeRangeOption,
} from '../../patterns'
import { formatCount } from '../admin-adoption/sections'
import {
  ACTIVITY_WINDOWS,
  FILTER_KEYS,
  activityApi,
  type ActivityCursor,
  type ActivityFacets,
  type ActivityFilters,
  type ActivityKpis,
  type ActivityPage,
  type ActivityRow,
  type ActivityWindow,
  type FilterKey,
} from './api'
import { formatPercent } from '../../patterns/numberFormat'
import { personLabel } from '../../patterns/personLabel'
import { loadFailureReason } from '../../api/errorMessages'

const EVENTS = { one: 'event', other: 'events' }
const LIVE_INTERVAL = 30_000

export type ActivitySearch = Partial<Record<FilterKey, string>> & {
  window?: ActivityWindow
  q?: string
  self_reads?: '1'
  live?: '1'
}

const FILTER_LABELS: Record<FilterKey, string> = {
  user_id: 'User',
  action_prefix: 'Action',
  result_class: 'Result',
  source: 'Source',
  resource_prefix: 'Resource type',
}

const RESULT_CLASS_LABELS: Record<string, string> = {
  success: 'success',
  error: 'errors',
  denied: 'denied / blocked',
  none: 'no result',
  other: 'other',
}

const SELF_READS = 'Include Activity Center reads'
const LIVE = 'Live refresh (30s)'

const WINDOW_LABELS: Record<ActivityWindow, { label: string; title: string }> = {
  '60': { label: '1h', title: 'Last hour' },
  '360': { label: '6h', title: 'Last 6 hours' },
  '1440': { label: '24h', title: 'Last 24 hours' },
  '10080': { label: '7d', title: 'Last 7 days' },
  '43200': { label: '30d', title: 'Last 30 days' },
}

const WINDOW_OPTIONS: TimeRangeOption<ActivityWindow>[] = ACTIVITY_WINDOWS.map((value) => ({
  value,
  ...WINDOW_LABELS[value],
}))

function filtered(filters: ActivityFilters): boolean {
  return Boolean(filters.q) || FILTER_KEYS.some((key) => filters[key])
}

function count(value: number | null | undefined): string {
  return value == null ? '—' : formatCount(value)
}

function resourcePrefixLabel(value: string): string {
  return value.replace(/:$/, '').replace(/_/g, ' ')
}

function resourceTypeOf(resource: string | null | undefined): string | undefined {
  if (!resource) return undefined
  const at = resource.indexOf(':')
  return at > 0 ? resource.slice(0, at + 1) : undefined
}

function asText(value: unknown, labels?: Record<string, string>): string {
  if (value == null || value === '') return ''
  let text: string
  if (typeof value === 'string') {
    try {
      text = JSON.stringify(JSON.parse(value), null, 2)
    } catch {
      text = value
    }
  } else text = JSON.stringify(value, null, 2)
  for (const [key, label] of Object.entries(labels ?? {}))
    text = text.split(JSON.stringify(key)).join(JSON.stringify(`${label} (${key})`))
  return text
}

function resourceOf(row: ActivityRow): string {
  return (row.resource && row.group_labels?.[row.resource]) || row.resource || '—'
}

function nonAccountActor(id: string | null | undefined): string | undefined {
  if (id === 'system:session-analysis') return 'Session analysis'
  if (id === 'system' || id?.startsWith('system:')) return 'System'
  if (id === 'anonymous') return 'Anonymous'
  if (id?.startsWith('slack:') || id?.includes('@')) return id
}

function userOf(row: ActivityRow): string {
  return personLabel({
    id: row.user_id,
    name: row.user_name || nonAccountActor(row.user_id),
    email: row.user_email,
  })
}

function durationOf(row: ActivityRow): string {
  return row.duration_ms == null ? '—' : `${formatCount(row.duration_ms)} ms`
}

function isError(row: ActivityRow): boolean {
  return /^(error|fail)/i.test(row.result ?? '')
}

type HrefFor = (patch: Partial<ActivitySearch>) => string
type SetFilters = (patch: Partial<ActivitySearch>) => void

function kpiTiles(kpis: ActivityKpis, filters: ActivityFilters, hrefFor: HrefFor): KpiTile[] {
  const clear = Object.fromEntries(FILTER_KEYS.map((key) => [key, undefined]))
  const errorsOnly = filters.result_class === 'error'
  return [
    {
      label: 'Events',
      value: count(kpis.events_total),
      footnote: 'audit events in window',
      href: hrefFor({ ...clear, q: undefined }),
      current: !filtered(filters),
    },
    {
      label: 'Active users',
      value: count(kpis.active_users),
      footnote: 'people with activity',
    },
    {
      label: 'Error rate',
      value: `${formatPercent(kpis.error_rate, { digits: 2, fixed: true })}`,
      footnote: `${count(kpis.errors)} errors`,
      href: hrefFor({ result_class: errorsOnly ? undefined : 'error' }),
      current: errorsOnly,
    },
    {
      label: 'p95 duration',
      value: kpis.p95_duration_ms == null ? '—' : `${formatCount(kpis.p95_duration_ms)} ms`,
      footnote: `${Math.round(kpis.duration_coverage * 100)}% measured`,
    },
  ]
}

function KpiOverview({
  kpis,
  filters,
  hrefFor,
}: {
  kpis: ActivityKpis
  filters: ActivityFilters
  hrefFor: HrefFor
}) {
  return (
    <KpiTiles
      label="Activity in the selected window"
      tiles={kpiTiles(kpis, filters, hrefFor)}
      columns={4}
    />
  )
}

const COLUMNS: Column<ActivityRow>[] = [
  { id: 'when', header: 'Time', cell: (row) => <Timestamp value={row.timestamp ?? null} /> },
  {
    id: 'user',
    header: 'User',
    cell: (row) => {
      const label = userOf(row)
      const deleted =
        row.user_id && !row.user_name && !row.user_email && !nonAccountActor(row.user_id)
      return (
        <span title={row.user_id ?? undefined}>
          {deleted ? <StatusMark tone="unavailable" label={label} /> : label}
          {row.user_id && (row.user_name || row.user_email) && ` · ${row.user_id.slice(0, 8)}`}
        </span>
      )
    },
  },
  { id: 'source', header: 'Source', cell: (row) => row.source || '—' },
  { id: 'action', header: 'Action', cell: (row) => row.action || '—' },
  { id: 'resource', header: 'Resource', cell: (row) => resourceOf(row) },
  { id: 'duration', header: 'Duration', cell: durationOf },
  { id: 'result', header: 'Result', cell: (row) => row.result || '—' },
]

function EventDetail({
  row,
  onClose,
  setFilters,
}: {
  row: ActivityRow | null
  onClose: () => void
  setFilters: SetFilters
}) {
  const apply = (patch: Partial<ActivitySearch>) => {
    setFilters(patch)
    onClose()
  }
  const resourceType = resourceTypeOf(row?.resource)
  const params = asText(row?.params, row?.group_labels)
  const before = asText(row?.params_before, row?.group_labels)
  const outcome = asText(row?.result_payload, row?.group_labels)
  return (
    <SidePanel
      open={row !== null}
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
      title={row?.action || 'Event'}
      subtitle={row?.timestamp ? <Timestamp value={row.timestamp} /> : undefined}
      footer={
        row && (
          <>
            {row.user_id && (
              <Button variant="secondary" onClick={() => apply({ user_id: row.user_id! })}>
                Filter to this user
              </Button>
            )}
            {row.action && (
              <Button variant="secondary" onClick={() => apply({ action_prefix: row.action! })}>
                Filter to this action
              </Button>
            )}
            {resourceType && (
              <Button variant="secondary" onClick={() => apply({ resource_prefix: resourceType })}>
                Filter to this resource type
              </Button>
            )}
          </>
        )
      }
    >
      {row && (
        <>
          <FactList
            facts={[
              { label: 'When', value: <Timestamp value={row.timestamp ?? null} /> },
              { label: 'User', value: userOf(row), title: row.user_id ?? undefined },
              { label: 'Source', value: row.source || '—' },
              { label: 'Resource', value: resourceOf(row) },
              { label: 'Duration', value: durationOf(row) },
              {
                label: 'Result',
                value: row.result || '—',
                tone: isError(row) ? 'warn' : undefined,
              },
              { label: 'Client IP', value: row.client_ip || '—' },
              { label: 'Correlation', value: row.correlation_id || '—' },
            ]}
          />
          {params && <CodeBlock label="Params" code={params} />}
          {before && <CodeBlock label="Params before" code={before} />}
          {outcome && <CodeBlock label="Result payload" code={outcome} />}
        </>
      )}
    </SidePanel>
  )
}

function EventsTable({
  api,
  filters,
  live,
  setFilters,
}: {
  api: ApiClient
  filters: ActivityFilters
  live: boolean
  setFilters: SetFilters
}) {
  const [selected, setSelected] = useState<ActivityRow | null>(null)
  const query = useInfiniteQuery({
    queryKey: ['admin-activity', 'timeline', filters],
    queryFn: ({ pageParam }): Promise<ActivityPage> =>
      activityApi(api).timeline(filters, pageParam),
    initialPageParam: null as ActivityCursor | null,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    placeholderData: keepPreviousData,
    refetchInterval: live ? LIVE_INTERVAL : false,
  })
  const rows = query.isPlaceholderData ? [] : (query.data?.pages.flatMap((page) => page.rows) ?? [])
  const state =
    query.isPending || query.isPlaceholderData
      ? 'loading'
      : query.isError && !query.isFetchNextPageError
        ? 'failed'
        : rows.length > 0
          ? 'ready'
          : filtered(filters)
            ? 'nothing_found'
            : 'empty'
  return (
    <>
      <IndexBody<ActivityRow>
        columns={COLUMNS}
        rows={rows}
        rowKey={(row) => String(row.id)}
        state={state}
        onRowActivate={setSelected}
        tableClassName="ds-table"
        messages={{
          loading: 'Loading activity…',
          empty: 'No activity in this window.',
          nothingFound: 'No activity matches these filters.',
          failed: `Couldn't load the activity. ${loadFailureReason(query.error)}`,
        }}
        onRetry={() => void query.refetch()}
      />
      {query.isFetchNextPageError && (
        <LoadFailed
          what="more events"
          query={{ error: query.error, refetch: () => query.fetchNextPage() }}
        />
      )}
      {rows.length > 0 && !query.isFetchNextPageError && (
        <LoadMore
          hasMore={query.hasNextPage}
          busy={query.isFetchingNextPage}
          onLoad={() => void query.fetchNextPage()}
          shown={{ count: rows.length, noun: 'events' }}
        />
      )}
      <EventDetail row={selected} onClose={() => setSelected(null)} setFilters={setFilters} />
    </>
  )
}

function facetsFor(facets: ActivityFacets | undefined): Facet<never>[] {
  const users = facets?.users ?? {}
  return [
    ...FILTER_KEYS.map((key): Facet<never> => ({
      key,
      label: FILTER_LABELS[key],
      values: () => [],
      single: true,
      counts: facets?.counts[key] ?? {},
      ...(key === 'user_id'
        ? {
            valueInTitle: true,
            display: (id: string) => {
              const label = Object.hasOwn(users, id) ? users[id] : undefined
              return label === id
                ? personLabel({ id, name: nonAccountActor(id) })
                : (label ?? nonAccountActor(id) ?? 'Unknown user')
            },
          }
        : {}),
      ...(key === 'result_class'
        ? { display: (value: string) => RESULT_CLASS_LABELS[value] ?? value }
        : {}),
      ...(key === 'resource_prefix' ? { display: resourcePrefixLabel } : {}),
    })),
    {
      key: 'self_reads',
      label: 'Own reads',
      values: () => [],
      single: true,
      options: [SELF_READS],
    },
    { key: 'live', label: 'Refresh', values: () => [], single: true, options: [LIVE] },
  ]
}

function selectionOf(filters: ActivityFilters, live: boolean): FacetSelection {
  return {
    ...Object.fromEntries(FILTER_KEYS.map((key) => [key, filters[key] ? [filters[key]] : []])),
    self_reads: filters.self_reads ? [SELF_READS] : [],
    live: live ? [LIVE] : [],
  }
}

function patchOf(selection: FacetSelection): Partial<ActivitySearch> {
  return {
    ...Object.fromEntries(FILTER_KEYS.map((key) => [key, selection[key]?.[0]])),
    self_reads: selection.self_reads?.length ? '1' : undefined,
    live: selection.live?.length ? '1' : undefined,
  }
}

function EventsToolbar({
  api,
  filters,
  live,
  total,
  term,
  setTerm,
  setFilters,
}: {
  api: ApiClient
  filters: ActivityFilters
  live: boolean
  total: number | undefined
  term: string
  setTerm: (term: string) => void
  setFilters: SetFilters
}) {
  const menu = useFacetMenu()
  const query = useQuery({
    queryKey: ['admin-activity', 'facets', filters],
    queryFn: () => activityApi(api).facets(filters),
    placeholderData: keepPreviousData,
    refetchInterval: live ? LIVE_INTERVAL : false,
  })
  const facets = facetsFor(query.data)
  const selection = selectionOf(filters, live)
  const onChange = (next: FacetSelection) => setFilters(patchOf(next))
  return (
    <>
      {total !== undefined && (
        <ListSearch count={total} noun={EVENTS} value={term} onChange={setTerm} />
      )}
      <FacetFilter<never>
        label="Filter activity"
        facets={facets}
        rows={[]}
        selection={selection}
        onChange={onChange}
        menu={menu}
        counts
      />
      <FacetChips facets={facets} selection={selection} onChange={onChange} onEdit={menu.openAt} />
    </>
  )
}

export interface ActivityContext {
  api: ApiClient
  filters: ActivityFilters
  live: boolean
  health: string | undefined
  setFilters: SetFilters
  hrefFor: HrefFor
  term: string
  setTerm: (term: string) => void
}

export function activitySections(kpis: ActivityKpis, context: ActivityContext): DetailSection[] {
  const { api, filters, live, health, setFilters, hrefFor, term, setTerm } = context
  return [
    {
      id: 'overview',
      title: 'This window',
      meta: health,
      frame: false,
      actions: (
        <TimeRange
          value={filters.window}
          options={WINDOW_OPTIONS}
          onChange={(window) => setFilters({ window })}
        />
      ),
      body: <KpiOverview kpis={kpis} filters={filters} hrefFor={hrefFor} />,
    },
    {
      id: 'events',
      title: 'Events',
      meta: 'Admin, API and sync events, newest first',
      actions: (
        <EventsToolbar
          api={api}
          filters={filters}
          live={live}
          total={kpis?.events_total ?? undefined}
          term={term}
          setTerm={setTerm}
          setFilters={setFilters}
        />
      ),
      body: <EventsTable api={api} filters={filters} live={live} setFilters={setFilters} />,
    },
  ]
}
