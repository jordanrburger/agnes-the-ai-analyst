import { StatusMark } from '../../patterns/StatusMark'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { stateAction } from '../../patterns/IndexBody'
import {
  FacetChips,
  FacetFilter,
  FactStrip,
  IndexBody,
  KpiTiles,
  ListSearch,
  Pager,
  StateView,
  TimeRange,
  Timestamp,
  TitleCell,
  UrlTabs,
  useFacetMenu,
  type Column,
  type DetailSection,
  type Facet,
  type FacetSelection,
  type KpiTile,
  type QueryLike,
  type TimeRangeOption,
} from '../../patterns'
import { formatCount, formatUsd } from '../admin-adoption/sections'
import {
  FILTER_KEYS,
  GROUP_BYS,
  LLM_WINDOWS,
  MAX_OFFSET,
  PAGE_SIZE,
  TELEMETRY_WINDOWS,
  summaryWindow,
  telemetryApi,
  type FilterKey,
  type GroupBy,
  type LlmGroup,
  type LlmWindow,
  type McpClientRow,
  type QueryTableRow,
  type QuietMember,
  type QuietTelemetry,
  type SummaryWindow,
  type TelemetryFacets,
  type TelemetryFilters,
  type TelemetryKpis,
  type TelemetryWindow,
  type UsageQuery,
} from './api'
import { formatBytes, formatPercent, formatUsd as dollars } from '../../patterns/numberFormat'

const EVENTS = { one: 'event', other: 'events' }

export type TelemetrySearch = {
  window?: TelemetryWindow
  group?: GroupBy
  q?: string
  username?: string
  tool_name?: string
  source?: string
  event_type?: string
  only_errors?: '1'
  page?: number
}

const FILTER_LABELS: Record<FilterKey, string> = {
  username: 'User',
  tool_name: 'Tool',
  source: 'Source',
  event_type: 'Event',
}

const ERRORS_ONLY = 'Errors only'

const ROW_FILTERS: Partial<Record<GroupBy, FilterKey>> = {
  username: 'username',
  tool_name: 'tool_name',
  source: 'source',
}

function kpisQuery(api: ApiClient, filters: TelemetryFilters) {
  return {
    queryKey: [
      'admin-telemetry',
      'kpis',
      filters.window,
      filters.q,
      ...FILTER_KEYS.map((key) => filters[key] ?? null),
      filters.only_errors === true,
    ],
    queryFn: () => telemetryApi(api).kpis(filters),
    placeholderData: keepPreviousData,
  }
}

function filtered(filters: TelemetryFilters): boolean {
  return (
    Boolean(filters.q) || filters.only_errors === true || FILTER_KEYS.some((key) => filters[key])
  )
}

const WINDOW_LABELS: Record<TelemetryWindow, { label: string; title: string }> = {
  '1440': { label: '24h', title: 'Last 24 hours' },
  '10080': { label: '7d', title: 'Last 7 days' },
  '43200': { label: '30d', title: 'Last 30 days' },
  '129600': { label: '90d', title: 'Last 90 days' },
  '525600': { label: '365d', title: 'Last 365 days' },
}

export const WINDOW_OPTIONS: TimeRangeOption<TelemetryWindow>[] = TELEMETRY_WINDOWS.map(
  (value) => ({ value, ...WINDOW_LABELS[value] }),
)

const LLM_LABELS: Record<LlmWindow, { label: string; title: string }> = {
  '1d': { label: '24h', title: 'Last 24 hours' },
  '7d': { label: '7d', title: 'Last 7 days' },
  '30d': { label: '30d', title: 'Last 30 days' },
  all: { label: 'All', title: 'All time' },
}

const LLM_OPTIONS: TimeRangeOption<LlmWindow>[] = LLM_WINDOWS.map((value) => ({
  value,
  ...LLM_LABELS[value],
}))

const SUMMARY_TITLES: Record<SummaryWindow, string> = {
  '7d': 'last 7 days',
  '30d': 'last 30 days',
  all: 'all time',
}

const GROUP_TITLES: Record<GroupBy, string> = {
  day: 'Day',
  username: 'User',
  tool_name: 'Tool',
  source: 'Source',
  ref_id: 'Plugin',
  raw: 'Raw events',
}

function count(value: number | null | undefined): string {
  return value == null ? '—' : formatCount(value)
}

type HrefFor = (patch: Partial<TelemetrySearch>) => string

function kpiTiles(
  kpis: TelemetryKpis,
  filters: TelemetryFilters,
  group: GroupBy | undefined,
  hrefFor: HrefFor,
): KpiTile[] {
  const clear = Object.fromEntries(FILTER_KEYS.map((key) => [key, undefined]))
  return [
    {
      label: 'Events',
      value: count(kpis.events_total),
      footnote: 'tool and skill events',
      href: hrefFor({ ...clear, q: undefined, only_errors: undefined }),
      current: !filtered(filters),
    },
    {
      label: 'Distinct users',
      value: count(kpis.distinct_users),
      footnote: 'people',
      href: hrefFor({ group: 'username' }),
      current: group === 'username',
    },
    {
      label: 'Distinct tools',
      value: count(kpis.distinct_tools),
      footnote: 'tools and skills',
      href: hrefFor({ group: 'tool_name' }),
      current: group === 'tool_name',
    },
    {
      label: 'Error rate',
      value: `${formatPercent(kpis.error_rate, { digits: 2, fixed: true })}`,
      footnote: `${count(kpis.errors)} of ${count(kpis.events_total)} tool events`,
      href: hrefFor({ only_errors: filters.only_errors ? undefined : '1' }),
      current: filters.only_errors === true,
    },
    {
      label: 'Cost',
      value: formatUsd(kpis.cost_usd ?? null),
      footnote: filters.username
        ? `LLM spend in window · ${filters.username} only, other filters ignored`
        : 'LLM spend in window · all users, other filters ignored',
    },
  ]
}

function KpiOverview({
  api,
  filters,
  group,
  hrefFor,
}: {
  api: ApiClient
  filters: TelemetryFilters
  group: GroupBy | undefined
  hrefFor: HrefFor
}) {
  const query = useQuery(kpisQuery(api, filters))
  if (query.data) {
    return (
      <KpiTiles
        label="Usage in the selected window"
        tiles={kpiTiles(query.data, filters, group, hrefFor)}
        columns={3}
      />
    )
  }
  return query.isError ? (
    <StateView
      state="failed"
      message="Failed to load usage metrics."
      action={stateAction('failed', undefined, undefined, () => void query.refetch())}
    />
  ) : (
    <StateView state="loading" message="Loading usage metrics…" />
  )
}

type EventRow = UsageQuery['rows'][number]

function whatOf(row: EventRow): string {
  return row.tool_name || row.skill_name || row.subagent_type || row.command_name || ''
}

const RAW_COLUMNS: Column<EventRow>[] = [
  { id: 'when', header: 'When', cell: (row) => <Timestamp value={row.occurred_at} /> },
  { id: 'user', header: 'User', cell: (row) => row.username || '—' },
  { id: 'source', header: 'Source', cell: (row) => row.source || 'other' },
  { id: 'event', header: 'Event', cell: (row) => row.event_type ?? '' },
  { id: 'what', header: 'Tool / Skill / Subagent', cell: whatOf },
  {
    id: 'error',
    header: 'Err?',
    cell: (row) => (row.is_error ? <StatusMark tone="failed" label="Error" /> : null),
  },
]

function groupColumns(groupBy: GroupBy): Column<EventRow>[] {
  return [
    {
      id: 'bucket',
      header: GROUP_TITLES[groupBy],
      cell: (row) => (row.bucket == null ? '—' : String(row.bucket)),
    },
    { id: 'invocations', header: 'Invocations', cell: (row) => count(row.invocations) },
    { id: 'users', header: 'Users', cell: (row) => count(row.distinct_users) },
    { id: 'sessions', header: 'Sessions', cell: (row) => count(row.distinct_sessions) },
    { id: 'errors', header: 'Errors', cell: (row) => count(row.errors) },
  ]
}

function EventsTable({
  api,
  filters,
  groupBy,
  page,
  setFilters,
}: {
  api: ApiClient
  filters: TelemetryFilters
  groupBy: GroupBy
  page: number
  setFilters: (patch: Partial<TelemetrySearch>) => void
}) {
  const query = useQuery({
    queryKey: ['admin-telemetry', 'events', filters, groupBy, page],
    queryFn: () => telemetryApi(api).events(filters, groupBy, (page - 1) * PAGE_SIZE),
    placeholderData: keepPreviousData,
  })
  const rowFilter = ROW_FILTERS[groupBy]
  const state = query.isPending
    ? 'loading'
    : query.isError
      ? 'failed'
      : query.data.rows.length > 0
        ? 'ready'
        : filtered(filters) || page > 1
          ? 'nothing_found'
          : 'empty'
  return (
    <>
      <IndexBody<EventRow>
        columns={groupBy === 'raw' ? RAW_COLUMNS : groupColumns(groupBy)}
        rows={query.data?.rows}
        rowKey={(row) => String(groupBy === 'raw' ? row.id : row.bucket)}
        state={state}
        onRowActivate={
          rowFilter
            ? (row) => {
                if (row.bucket != null)
                  setFilters({ [rowFilter]: String(row.bucket), group: undefined })
              }
            : undefined
        }
        tableClassName="ds-table"
        messages={{
          loading: 'Loading usage…',
          empty: 'No usage data in this window.',
          nothingFound: 'No usage matches these filters.',
          failed: 'Failed to load usage.',
        }}
      />
      {query.data && (
        <Pager
          label="Usage pages"
          page={page}
          range={{
            total: query.data.total,
            pageSize: PAGE_SIZE,
            noun: 'events',
            reachable: MAX_OFFSET + PAGE_SIZE,
          }}
          previousLabel="Newer"
          nextLabel="Older"
        />
      )}
    </>
  )
}

const QUERY_COLUMNS: Column<QueryTableRow>[] = [
  {
    id: 'table',
    header: 'Table',
    cell: (row) => (
      <span className="tw:flex tw:items-center tw:gap-2">
        {row.table_id ?? '—'}
        {row.registered === false && (
          <span title="Not in the table registry">
            <StatusMark tone="draft" label="Unregistered" />
          </span>
        )}
      </span>
    ),
  },
  { id: 'queries', header: 'Queries', cell: (row) => count(row.queries) },
  { id: 'failed', header: 'Failed', cell: (row) => count(row.failed) },
  { id: 'remote', header: 'Remote', cell: (row) => count(row.remote) },
  { id: 'local', header: 'Local', cell: (row) => count(row.local) },
  { id: 'scan', header: 'Scan bytes', cell: (row) => formatBytes(row.scan_bytes ?? 0) },
]

function useTelemetrySummary(api: ApiClient, window: TelemetryWindow) {
  return useQuery({
    queryKey: ['admin-telemetry', 'summary', summaryWindow(window)],
    queryFn: () => telemetryApi(api).summary(window),
  })
}

function QueryTelemetryTable({ api, window }: { api: ApiClient; window: TelemetryWindow }) {
  const query = useTelemetrySummary(api, window)
  const data = query.data?.queryTelemetry
  const tables = data?.top_tables ?? []
  return (
    <>
      {data && (
        <FactStrip
          label="Query totals"
          facts={[
            { label: 'Scanned', value: formatBytes(data.total_scan_bytes ?? 0) },
            { label: 'Remote queries', value: count(data.remote_queries) },
            { label: 'Local queries', value: count(data.local_queries) },
            { label: 'Snapshots', value: count(data.snapshot_creates) },
          ]}
        />
      )}
      <IndexBody<QueryTableRow>
        columns={QUERY_COLUMNS}
        rows={tables}
        rowKey={(row) => row.table_id ?? ''}
        state={
          query.isPending
            ? 'loading'
            : query.isError
              ? 'failed'
              : tables.length > 0
                ? 'ready'
                : 'empty'
        }
        tableClassName="ds-table"
        messages={{
          loading: 'Loading query telemetry…',
          empty: 'No query activity in this window.',
          failed: 'Failed to load query telemetry.',
        }}
      />
    </>
  )
}

const MCP_CLIENT_COLUMNS: Column<McpClientRow>[] = [
  { id: 'client', header: 'Client', cell: (row) => row.client || 'Unknown' },
  { id: 'calls', header: 'Tool calls', cell: (row) => count(row.tool_calls) },
  { id: 'failed', header: 'Failed', cell: (row) => count(row.failed) },
  { id: 'users', header: 'People', cell: (row) => count(row.users) },
]

function McpClientsTable({ api, window }: { api: ApiClient; window: TelemetryWindow }) {
  const query = useTelemetrySummary(api, window)
  const rows = query.data?.mcpClients ?? []
  return (
    <IndexBody<McpClientRow>
      columns={MCP_CLIENT_COLUMNS}
      rows={rows}
      rowKey={(row) => row.client ?? ''}
      state={
        query.isPending ? 'loading' : query.isError ? 'failed' : rows.length > 0 ? 'ready' : 'empty'
      }
      tableClassName="ds-table"
      messages={{
        loading: 'Loading MCP clients…',
        empty: 'No MCP tool calls in this window.',
        failed: 'Failed to load MCP clients.',
      }}
    />
  )
}

const LLM_COLUMNS: Column<LlmGroup>[] = [
  { id: 'workload', header: 'Workload', cell: (row) => row.key || '—' },
  { id: 'calls', header: 'Calls', cell: (row) => count(row.calls) },
  {
    id: 'failed',
    header: 'Failed',
    cell: (row) => {
      const failed = row.failed_calls ?? 0
      const types = row.error_types ?? []
      return types.length > 0 ? `${count(failed)} (${types.join(', ')})` : count(failed)
    },
  },
  { id: 'input', header: 'Input', cell: (row) => count(row.input_tokens) },
  { id: 'output', header: 'Output', cell: (row) => count(row.output_tokens) },
  { id: 'read', header: 'Cache read', cell: (row) => count(row.cache_read_tokens) },
  { id: 'write', header: 'Cache write', cell: (row) => count(row.cache_creation_tokens) },
  {
    id: 'share',
    header: 'Cached %',
    cell: (row) =>
      row.cached_input_share == null
        ? 'n/a'
        : `${formatPercent(row.cached_input_share, { digits: 1, fixed: true })}`,
  },
  { id: 'cost', header: 'Cost (USD)', cell: (row) => dollars(row.cost_usd ?? 0, 4) },
  { id: 'priced', header: 'Priced as', cell: (row) => (row.priced_models ?? []).join(', ') },
]

function LlmCostTable({ api, window }: { api: ApiClient; window: LlmWindow }) {
  const query = useQuery({
    queryKey: ['admin-telemetry', 'llm-cost', window],
    queryFn: () => telemetryApi(api).llmCost(window),
    retry: false,
  })
  const needsPostgres = query.error instanceof ApiError && query.error.status === 501
  const groups = query.data?.groups ?? []
  const totals = query.data?.totals
  return (
    <>
      {totals && (
        <FactStrip
          label="LLM cost totals"
          facts={[
            { label: 'Spend', value: dollars(totals.cost_usd ?? 0, 4) },
            { label: 'Calls', value: count(totals.calls) },
            { label: 'Failed calls', value: count(totals.failed_calls) },
          ]}
        />
      )}
      <IndexBody<LlmGroup>
        columns={LLM_COLUMNS}
        rows={groups}
        rowKey={(row) => row.key ?? ''}
        state={
          query.isPending
            ? 'loading'
            : needsPostgres
              ? 'blocked'
              : query.isError
                ? 'failed'
                : groups.length > 0
                  ? 'ready'
                  : 'empty'
        }
        tableClassName="ds-table"
        messages={{
          loading: 'Loading LLM cost…',
          empty: 'No LLM calls in this window.',
          failed: 'Failed to load LLM cost.',
          blocked: 'LLM cost needs the Postgres app-state backend.',
        }}
      />
    </>
  )
}

function lastActive(row: QuietMember): string | null {
  return row.last_upload_at ?? null
}

const QUIET_COLUMNS: Column<QuietMember>[] = [
  {
    id: 'person',
    header: 'Person',
    cell: (row) => (
      <TitleCell
        href={`/admin/users/${encodeURIComponent(row.user_id)}`}
        title={row.name || row.email}
        description={row.name ? row.email : null}
      />
    ),
  },
  {
    id: 'received',
    header: 'Last telemetry',
    cell: (row) => <Timestamp value={row.last_received_at} empty="None retained" />,
  },
  { id: 'active', header: 'Last active', cell: (row) => <Timestamp value={lastActive(row)} /> },
  {
    id: 'token',
    header: 'Telemetry token since',
    cell: (row) => <Timestamp value={row.token_minted_at} />,
  },
]

function QuietTable({ quiet }: { quiet: QuietTelemetry }) {
  return (
    <IndexBody<QuietMember>
      columns={QUIET_COLUMNS}
      rows={quiet.members}
      rowKey={(row) => row.user_id}
      state={quiet.members.length > 0 ? 'ready' : 'empty'}
      tableClassName="ds-table"
      messages={{
        loading: 'Loading…',
        empty: `Telemetry arrived from everyone with a telemetry token who was active in the last ${quiet.quiet_after_hours} hours.`,
      }}
    />
  )
}

function QuietBody({ query }: { query: QueryLike<QuietTelemetry> }) {
  if (query.data) return <QuietTable quiet={query.data} />
  return query.isError ? (
    <StateView
      state="failed"
      message="Failed to load who went quiet."
      action={stateAction('failed', undefined, undefined, () => void query.refetch?.())}
    />
  ) : (
    <StateView state="loading" message="Loading who went quiet…" />
  )
}

function quietSection(query: QueryLike<QuietTelemetry>): DetailSection {
  const quiet = query.data
  return {
    id: 'quiet',
    title: 'Telemetry gone quiet',
    meta: quiet
      ? `Sessions that ran in the last ${quiet.quiet_after_hours} hours were uploaded, but no Claude Code or Codex telemetry arrived · ${quiet.members.length} of ${quiet.token_holders} people with a telemetry token`
      : undefined,
    body: <QuietBody query={query} />,
    footer: (
      <>
        Active: a Claude Code or Codex session that ran in that time was uploaded; CLI use alone
        does not count. Also: <code>agnes admin telemetry quiet</code>.
      </>
    ),
  }
}

function facetsFor(facets: TelemetryFacets | undefined): Facet<never>[] {
  return [
    ...FILTER_KEYS.map((key) => ({
      key,
      label: FILTER_LABELS[key],
      values: () => [],
      single: true,
      counts: facets?.[key] ?? {},
    })),
    { key: 'only_errors', label: 'Errors', values: () => [], single: true, options: [ERRORS_ONLY] },
  ]
}

function selectionOf(filters: TelemetryFilters): FacetSelection {
  return {
    ...Object.fromEntries(FILTER_KEYS.map((key) => [key, filters[key] ? [filters[key]] : []])),
    only_errors: filters.only_errors ? [ERRORS_ONLY] : [],
  }
}

function patchOf(selection: FacetSelection): Partial<TelemetrySearch> {
  return {
    ...Object.fromEntries(FILTER_KEYS.map((key) => [key, selection[key]?.[0]])),
    only_errors: selection.only_errors?.length ? '1' : undefined,
  }
}

function EventsToolbar({
  api,
  filters,
  total,
  term,
  setTerm,
  setFilters,
}: {
  api: ApiClient
  filters: TelemetryFilters
  total: number | undefined
  term: string
  setTerm: (term: string) => void
  setFilters: (patch: Partial<TelemetrySearch>) => void
}) {
  const menu = useFacetMenu()
  const query = useQuery({
    queryKey: ['admin-telemetry', 'facets', filters.window],
    queryFn: () => telemetryApi(api).facets(filters.window),
  })
  const facets = facetsFor(query.data)
  const selection = selectionOf(filters)
  const onChange = (next: FacetSelection) => setFilters(patchOf(next))
  return (
    <>
      <ListSearch
        count={total ?? 0}
        noun={EVENTS}
        value={term}
        onChange={setTerm}
        placeholder={total === undefined ? 'Search events' : undefined}
      />
      <FacetFilter<never>
        label="Filter usage"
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

function EventsActions({
  api,
  filters,
  term,
  setTerm,
  setFilters,
}: {
  api: ApiClient
  filters: TelemetryFilters
  term: string
  setTerm: (term: string) => void
  setFilters: (patch: Partial<TelemetrySearch>) => void
}) {
  const totals = useQuery({
    ...kpisQuery(api, { window: filters.window, q: '' }),
    placeholderData: undefined,
  })
  const total = totals.data?.events_total
  if (!filtered(filters) && (totals.isPending || total === 0)) return null
  return (
    <EventsToolbar
      api={api}
      filters={filters}
      total={total}
      term={term}
      setTerm={setTerm}
      setFilters={setFilters}
    />
  )
}

export interface TelemetryContext {
  api: ApiClient
  filters: TelemetryFilters
  group: GroupBy | undefined
  page: number
  setFilters: (patch: Partial<TelemetrySearch>) => void
  hrefFor: HrefFor
  onWindowChange: (window: TelemetryWindow) => void
  term: string
  setTerm: (term: string) => void
  llmWindow: LlmWindow
  onLlmWindowChange: (window: LlmWindow) => void
  quiet?: QueryLike<QuietTelemetry>
}

export function telemetrySections(context: TelemetryContext): DetailSection[] {
  const { api, filters, group, page, setFilters, hrefFor, onWindowChange, term, setTerm } = context
  const { llmWindow, onLlmWindowChange, quiet } = context
  return [
    {
      id: 'overview',
      title: 'This window',
      frame: false,
      actions: (
        <TimeRange value={filters.window} options={WINDOW_OPTIONS} onChange={onWindowChange} />
      ),
      body: <KpiOverview api={api} filters={filters} group={group} hrefFor={hrefFor} />,
    },
    ...(quiet ? [quietSection(quiet)] : []),
    {
      id: 'events',
      title: 'Usage events',
      meta: 'Tool and skill invocations from Claude Code and chat',
      actions: (
        <EventsActions
          api={api}
          filters={filters}
          term={term}
          setTerm={setTerm}
          setFilters={setFilters}
        />
      ),
      body: (
        <UrlTabs
          label="Group usage by"
          source={{ param: 'group' }}
          defaultTab="day"
          resetParams={['page']}
          tabs={GROUP_BYS.map((groupBy) => ({
            id: groupBy,
            title: GROUP_TITLES[groupBy],
            content: (
              <EventsTable
                api={api}
                filters={filters}
                groupBy={groupBy}
                page={page}
                setFilters={setFilters}
              />
            ),
          }))}
        />
      ),
    },
    {
      id: 'queries',
      title: 'Query telemetry',
      meta: `Top tables · ${SUMMARY_TITLES[summaryWindow(filters.window)]}`,
      body: <QueryTelemetryTable api={api} window={filters.window} />,
    },
    {
      id: 'mcp-clients',
      title: 'MCP clients',
      meta: `Tool calls by client · ${SUMMARY_TITLES[summaryWindow(filters.window)]}`,
      body: <McpClientsTable api={api} window={filters.window} />,
      footer: (
        <>
          Also: <code>agnes admin telemetry mcp-clients</code>.
        </>
      ),
    },
    {
      id: 'llm-cost',
      title: 'LLM cost',
      meta: 'By workload',
      actions: (
        <TimeRange
          label="LLM cost window"
          value={llmWindow}
          options={LLM_OPTIONS}
          onChange={onLlmWindowChange}
        />
      ),
      body: <LlmCostTable api={api} window={llmWindow} />,
      footer: (
        <>
          Also: <code>agnes admin telemetry llm-cost</code>, and the <code>agnes_llm_calls</code>{' '}
          table in the <code>agnes-usage</code> package.
        </>
      ),
    },
  ]
}
