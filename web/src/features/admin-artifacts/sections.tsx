import { Button } from '@keboola/design'
import { Link2Off } from '@keboola/design/icons'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import {
  Chart,
  FactStrip,
  IconButton,
  IndexSection,
  InfoTip,
  KpiTiles,
  ListRow,
  StateView,
  StatusMark,
  TimeRange,
  TitleCell,
  Timestamp,
  UrlTabs,
  formatBytes,
  formatNumber,
  formatPercent,
  type Column,
  type DetailSection,
  type KpiTile,
  type StripFact,
  Pager,
  PersonAvatar,
  QUICK_FILTER_THRESHOLD,
  ResourceName,
  SHARING_LABEL,
  pluralize,
} from '../../patterns'
import { useUrlSearchTerm } from '../../patterns/listState'
import { durationText } from '../../patterns/moment'
import { SectionCard } from '../../patterns/SectionCard'
import {
  FINISHED_WORD,
  SETTLED_TONES,
  STATUS_WORDS,
  type StatusTone,
} from '../../patterns/statusWords'
import {
  SECTIONS,
  WINDOWS,
  adminArtifactsApi,
  type AttentionSection,
  type DataIdentity,
  type ExposureSection,
  type LiveDataSection,
  type OutsideArtifact,
  type ReadingSection,
  type SectionId,
  type ServicesSection,
  type TopRead,
  type UsageOwner,
  type UsageSection,
  type UsageSurface,
  type WindowDays,
} from './api'
import { PublicLinkOff, RetryPreviews } from './actions'

export const NOT_MEASURED = 'Not measured'
const SEARCH_DELAY_MS = 300

const TAB_TITLES: Record<SectionId, string> = {
  attention: 'Attention',
  usage: 'Usage',
  exposure: 'Exposure',
  live_data: 'Live data',
  reading: 'Reading',
  services: 'Services',
}

const CHANNEL_WORDS: Record<UsageSurface['channel'], string> = {
  web_session: 'Web session',
  mcp: 'MCP',
  cli_api: 'CLI and API token',
  scheduler: 'Scheduler',
  unknown: 'Unknown',
}

const WEB_DETAIL_WORDS: Record<NonNullable<UsageSurface['web_detail']>, string> = {
  editor: 'web editor',
  chat_file: 'chat file',
  other: 'web, other',
}

const AUTHOR_WORDS: Record<UsageSurface['author'], string> = {
  person: 'Person',
  agent: 'Agent',
  personal_agent: 'Personal artifact agent',
}

export interface OverviewContext {
  api: ApiClient
  window: WindowDays
  page: number
  q: string
  onPageChange: (page: number) => void
  onQueryChange: (q: string) => void
  onWindowChange: (value: WindowDays) => void
}

function count(value: number | null | undefined): string {
  return value == null ? NOT_MEASURED : formatNumber(value)
}

function share(value: number | null | undefined): string {
  return value == null ? NOT_MEASURED : formatPercent(value)
}

function age(seconds: number | null | undefined): string {
  return seconds == null ? NOT_MEASURED : durationText(seconds * 1000)
}

function defined(definitions: Record<string, string> | undefined, key: string, text: ReactNode) {
  const definition = definitions?.[key]
  return (
    <>
      {text}
      {definition && <InfoTip label="What this counts">{definition}</InfoTip>}
    </>
  )
}

function tile(
  definitions: Record<string, string> | undefined,
  key: string,
  label: string,
  value: ReactNode,
  footnote: ReactNode,
): KpiTile {
  return { label, value, footnote: defined(definitions, key, footnote) }
}

function AsOf({ at, extra }: { at: string; extra?: ReactNode }) {
  return (
    <p className="tw:text-sm tw:text-muted-foreground">
      As of <Timestamp value={at} />
      {extra}
    </p>
  )
}

function fact(
  definitions: Record<string, string> | undefined,
  key: string,
  label: string,
  value: ReactNode,
): StripFact {
  const definition = definitions?.[key]
  return definition ? { label, value, hint: definition } : { label, value }
}

interface Labelled {
  tone: StatusTone
  label: string
}

const REVIEW_STATES: Record<string, Labelled> = {
  pending: { tone: 'waiting', label: 'Waiting for the check' },
  approved: { tone: 'ready', label: 'Approved' },
  flagged: { tone: 'needs-you', label: 'Flagged' },
  needs_admin: { tone: 'needs-you', label: 'Held for an admin' },
  error: { tone: 'failed', label: 'Check failed' },
}

const JOB_STATES: Record<string, Labelled> = {
  queued: { tone: 'running', label: 'Queued' },
  running: { tone: 'running', label: STATUS_WORDS.running },
  done: { tone: 'ready', label: FINISHED_WORD },
  succeeded: { tone: 'ready', label: FINISHED_WORD },
  failed: { tone: 'failed', label: STATUS_WORDS.failed },
  queue_timeout: { tone: 'failed', label: 'Timed out waiting' },
  interrupted: { tone: 'failed', label: 'Interrupted' },
  cancelled: { tone: 'stopped', label: STATUS_WORDS.stopped },
}

function labelled(map: Record<string, Labelled>, state: string): Labelled {
  return map[state] ?? { tone: 'stopped', label: state }
}

interface StateCount {
  state: string
  count: number
}

function stateRows(counts: Record<string, number>): StateCount[] {
  return Object.entries(counts).map(([state, count]) => ({ state, count }))
}

function StateTable({
  rows,
  map,
  noun,
  param,
  empty,
}: {
  rows: StateCount[]
  map: Record<string, Labelled>
  noun: string
  param: string
  empty: string
}) {
  const columns: Column<StateCount>[] = [
    {
      id: 'state',
      header: 'State',
      cell: (row) => {
        const word = labelled(map, row.state)
        if (SETTLED_TONES.has(word.tone)) return word.label
        return <StatusMark tone={word.tone} label={word.label} quiet />
      },
    },
    { id: 'count', header: noun, cell: (row) => formatNumber(row.count) },
  ]
  return (
    <RecordTable<StateCount>
      noun={noun.toLowerCase()}
      param={`${param}_q`}
      rows={rows}
      columns={columns}
      rowKey={(row) => row.state}
      searchText={(row) => [labelled(map, row.state).label]}
      empty={empty}
    />
  )
}

function RecordTable<T>({
  noun,
  param,
  rows,
  columns,
  rowKey,
  searchText,
  empty,
}: {
  noun: string
  param: string
  rows: T[]
  columns: Column<T>[]
  rowKey: (row: T) => string
  searchText: (row: T) => string[]
  empty: string
}) {
  const { term, setTerm } = useUrlSearchTerm(param)
  return (
    <IndexSection
      headless
      title={noun}
      query={{ data: rows, isPending: false, isError: false, error: null }}
      search={
        rows.length > QUICK_FILTER_THRESHOLD
          ? { label: `Search ${noun}`, value: term, onChange: setTerm, searchText }
          : undefined
      }
      empty={<StateView state="empty" message={empty} />}
      nothingFound={`No ${noun} match this search.`}
      body={{
        columns,
        rowKey,
        tableClassName: 'ds-table',
        messages: { loading: `Loading ${noun}…`, empty },
      }}
    />
  )
}

export function TryAgain({ onRetry }: { onRetry: () => void }) {
  return (
    <Button type="button" variant="secondary" onClick={onRetry}>
      Try again
    </Button>
  )
}

function useSection<S extends SectionId>(
  api: ApiClient,
  section: S,
  window: WindowDays,
  page = 1,
  q = '',
) {
  return useQuery({
    queryKey: ['admin-artifacts', section, window, page, q],
    queryFn: () => adminArtifactsApi(api).section(section, window, page, q),
    placeholderData: section === 'exposure' ? keepPreviousData : undefined,
  })
}

function Loaded<T>({
  query,
  name,
  children,
}: {
  query: { isPending: boolean; isError: boolean; data?: T; refetch: () => unknown }
  name: string
  children: (data: T) => ReactNode
}) {
  if (query.isPending) return <StateView state="loading" message={`Loading ${name}…`} />
  if (query.isError || query.data === undefined)
    return (
      <StateView
        state="failed"
        message={`Could not check ${name}.`}
        action={<TryAgain onRetry={() => void query.refetch()} />}
      />
    )
  return <>{children(query.data)}</>
}

function AttentionPanel({ ctx }: { ctx: OverviewContext }) {
  const query = useSection(ctx.api, 'attention', ctx.window)
  return (
    <Loaded query={query} name="attention conditions">
      {(data: AttentionSection) => (
        <>
          <AsOf at={data.as_of} />
          <div className="tw:flex tw:flex-col tw:gap-1">
            {data.conditions.map((row) => {
              const failed = row.status !== 'ok'
              const open = !failed && (row.count ?? 0) > 0
              return (
                <ListRow
                  key={row.id}
                  href={row.link}
                  title={row.label}
                  sub={row.definition}
                  mark={open ? <StatusMark tone="needs-you" compact /> : undefined}
                  meta={
                    failed ? (
                      <StatusMark tone="unavailable" label="Could not be checked" />
                    ) : open ? (
                      formatNumber(row.count ?? 0)
                    ) : (
                      'None'
                    )
                  }
                  muted={!open && !failed}
                />
              )
            })}
          </div>
        </>
      )}
    </Loaded>
  )
}

const OWNER_COLUMNS: Column<UsageOwner>[] = [
  {
    id: 'owner',
    header: 'Owner',
    col: { width: '240px' },
    cell: (row) => <OwnerName name={row.name} email={row.email} id={row.user_id} />,
  },
  {
    id: 'kind',
    header: 'Kind',
    cell: (row) => (row.kind === 'service_account' ? 'Service account' : null),
  },
  {
    id: 'state',
    header: 'State',
    cell: (row) => (row.state === 'deactivated' ? 'Deactivated' : null),
  },
  { id: 'agent', header: 'Through an agent', cell: (row) => share(row.agent_version_share) },
  { id: 'artifacts', header: 'Artifacts', cell: (row) => formatNumber(row.artifacts) },
  { id: 'versions', header: 'Versions', cell: (row) => formatNumber(row.versions) },
  { id: 'bytes', header: 'Storage', cell: (row) => formatBytes(row.bytes) },
  {
    id: 'share',
    header: 'Share',
    cell: (row) => (
      <span className="tw:inline-flex tw:items-center tw:gap-2">
        {share(row.share)}
        {row.concentrated && <StatusMark tone="needs-you" compact label="Holds over half" />}
      </span>
    ),
  },
  {
    id: 'last',
    header: 'Last publish',
    cell: (row) => <Timestamp value={row.last_publish ?? null} empty="Never" />,
  },
]

const SURFACE_COLUMNS: Column<UsageSurface>[] = [
  {
    id: 'channel',
    header: 'Publish surface',
    cell: (row) =>
      row.web_detail
        ? `${CHANNEL_WORDS[row.channel]} · ${WEB_DETAIL_WORDS[row.web_detail]}`
        : CHANNEL_WORDS[row.channel],
  },
  { id: 'author', header: 'Author', cell: (row) => AUTHOR_WORDS[row.author] },
  { id: 'versions', header: 'Versions', cell: (row) => formatNumber(row.versions) },
  { id: 'people', header: 'People', cell: (row) => formatNumber(row.people) },
]

function surfaceKey(row: UsageSurface): string {
  return `${row.channel}:${row.web_detail ?? ''}:${row.author}`
}

function UsagePanel({ ctx }: { ctx: OverviewContext }) {
  const query = useSection(ctx.api, 'usage', ctx.window)
  return (
    <Loaded query={query} name="usage">
      {(data: UsageSection) => {
        const d = data.definitions
        const t = data.tiles
        const days = `last ${data.window_days} days`
        const tiles: KpiTile[] = [
          tile(d, 'artifacts', 'Artifacts', formatNumber(t.artifacts), 'trashed included'),
          tile(d, 'versions', 'Versions', formatNumber(t.versions), 'artifact and page versions'),
          tile(
            d,
            'recorded_version_bytes',
            'Recorded version storage',
            formatBytes(t.recorded_version_bytes),
            'not the whole bucket',
          ),
          tile(d, 'owners', 'Owners', formatNumber(t.owners), 'people and service accounts'),
        ]
        const facts: StripFact[] = [
          fact(d, 'created_in_window', `Created, ${days}`, formatNumber(t.created_in_window)),
          fact(
            d,
            'versions_in_window',
            `Versions published, ${days}`,
            formatNumber(t.versions_in_window),
          ),
          fact(d, 'trashed', 'Trashed', formatNumber(t.trashed)),
          fact(d, 'by_kind', 'Documents', formatNumber(data.by_kind.document)),
          fact(d, 'by_kind', 'Sheets', formatNumber(data.by_kind.sheet)),
          fact(d, 'by_kind', 'Spaces', formatNumber(data.by_kind.space)),
          fact(
            d,
            'personal_agent',
            'Personal artifact agent on',
            formatNumber(data.personal_agent.enabled_people),
          ),
          fact(
            d,
            'personal_agent',
            `People with an agent run, ${days}`,
            formatNumber(data.personal_agent.people_with_run),
          ),
        ]
        return (
          <>
            <AsOf at={data.as_of} />
            <KpiTiles label="Artifact usage" tiles={tiles} columns={4} />
            <SectionCard id="artifacts-usage-details" title="Window and kinds" titleAs="h3">
              <FactStrip label="Artifact usage details" facts={facts} />
            </SectionCard>
            <SectionCard id="artifacts-weekly" title="Per week" titleAs="h3" meta="Last 12 weeks">
              <Chart
                label="Artifacts created and versions published per week, last 12 weeks"
                kind="bar"
                data={data.weekly}
                xKey="week"
                series={[
                  { dataKey: 'created', name: 'Artifacts created', color: 1 },
                  { dataKey: 'versions', name: 'Versions published', color: 2 },
                ]}
                empty="Nothing was created or published in the last 12 weeks."
              />
            </SectionCard>
            <SectionCard
              id="artifacts-owners"
              title="Owners"
              titleAs="h3"
              meta={`Top ${formatNumber(data.owners.length)} of ${formatNumber(data.owners_total)} by storage`}
            >
              <RecordTable<UsageOwner>
                noun="owners"
                param="owner_q"
                rows={data.owners}
                columns={OWNER_COLUMNS}
                rowKey={(row) => row.user_id}
                searchText={(row) => [row.name ?? '', row.email ?? '', row.user_id]}
                empty="No artifacts yet."
              />
            </SectionCard>
            <SectionCard
              id="artifacts-surfaces"
              title="Publish surface"
              titleAs="h3"
              meta={defined(
                d,
                'surface_coverage_pct',
                data.surface_coverage_pct == null
                  ? `${NOT_MEASURED} · ${days}`
                  : `Coverage ${formatPercent(data.surface_coverage_pct / 100, { digits: 1 })} · ${days}`,
              )}
              description={d.surfaces}
            >
              <RecordTable<UsageSurface>
                noun="publish surfaces"
                param="surface_q"
                rows={data.surfaces}
                columns={SURFACE_COLUMNS}
                rowKey={surfaceKey}
                searchText={(row) => [
                  CHANNEL_WORDS[row.channel],
                  row.web_detail ? WEB_DETAIL_WORDS[row.web_detail] : '',
                  AUTHOR_WORDS[row.author],
                ]}
                empty="No version was published in this window."
              />
            </SectionCard>
          </>
        )
      }}
    </Loaded>
  )
}

function ArtifactName({ id, title, hidden }: { id: string; title: string; hidden: boolean }) {
  return hidden ? (
    <span className="tw:text-muted-foreground">{title}</span>
  ) : (
    <TitleCell href={`/artifacts/${encodeURIComponent(id)}`} title={title} />
  )
}

function OwnerName({
  name,
  email,
  id,
}: {
  name?: string | null
  email?: string | null
  id: string
}) {
  return (
    <ResourceName
      mark={
        <PersonAvatar
          aria-hidden
          user={{ name: name ?? undefined, email: email ?? '' }}
          size={24}
        />
      }
      title={name || email || id}
      meta={name && email ? email : undefined}
    />
  )
}

function outsideColumns(): Column<OutsideArtifact>[] {
  return [
    {
      id: 'title',
      header: 'Artifact',
      cell: (row) => (
        <ArtifactName id={row.artifact_id} title={row.title} hidden={row.title_hidden} />
      ),
    },
    {
      id: 'owner',
      header: 'Owner',
      col: { width: '240px' },
      cell: (row) => (
        <OwnerName name={row.owner_name} email={row.owner_email} id={row.owner_user_id} />
      ),
    },
    {
      id: 'level',
      header: 'Open as',
      cell: (row) =>
        row.level === 'public_link'
          ? row.guests
            ? 'Public link, guests'
            : 'Public link'
          : 'Guests',
    },
    { id: 'password', header: 'Password', cell: (row) => (row.password ? 'Yes' : 'No') },
    { id: 'live', header: 'Live data', cell: (row) => (row.live_data ? 'Yes' : 'No') },
    {
      id: 'change',
      header: 'Last requested change',
      cell: (row) =>
        row.last_requested_change ? (
          <span>
            {row.last_requested_change.by ?? 'Unknown'} ·{' '}
            <Timestamp value={row.last_requested_change.at ?? null} />
          </span>
        ) : (
          'Not in the audit log'
        ),
    },
    { id: 'reads', header: 'Reads', cell: (row) => formatNumber(row.read_events_in_window) },
    {
      id: 'anonymous',
      header: 'Anonymous reads',
      cell: (row) => formatNumber(row.anonymous_read_events),
    },
  ]
}

function ExposurePanel({ ctx }: { ctx: OverviewContext }) {
  const query = useSection(ctx.api, 'exposure', ctx.window, ctx.page, ctx.q)
  const [turningOff, setTurningOff] = useState<OutsideArtifact | null>(null)
  const [draft, setDraft] = useState(ctx.q)
  const { onQueryChange, q } = ctx
  useEffect(() => {
    if (draft.trim() === q.trim()) return
    const timer = setTimeout(() => onQueryChange(draft.trim()), SEARCH_DELAY_MS)
    return () => clearTimeout(timer)
  }, [draft, q, onQueryChange])
  const exposure = query.data
  const lastPage =
    exposure && !query.isFetching
      ? Math.max(1, Math.ceil(exposure.outside_total / exposure.outside_page_size))
      : null
  const { onPageChange } = ctx
  useEffect(() => {
    if (lastPage !== null && ctx.page > lastPage) onPageChange(lastPage)
  }, [ctx.page, lastPage, onPageChange])
  return (
    <Loaded query={query} name="exposure">
      {(data: ExposureSection) => {
        const d = data.definitions
        const t = data.tiles
        const link = t.public_link_active
        const tiles: KpiTile[] = [
          tile(d, 'private', SHARING_LABEL.private, formatNumber(t.private), 'only the owner'),
          tile(
            d,
            'groups_or_people',
            SHARING_LABEL.groups,
            formatNumber(t.groups_or_people),
            'shared by name',
          ),
          tile(
            d,
            'instance',
            SHARING_LABEL.everyone,
            formatNumber(t.instance),
            'the whole instance',
          ),
          tile(
            d,
            'public_link',
            SHARING_LABEL.public,
            formatNumber(link.total),
            `${formatNumber(link.without_password)} without a password`,
          ),
        ]
        const facts: StripFact[] = [
          fact(d, 'public_link', 'Public links with a password', formatNumber(link.with_password)),
          fact(d, 'public_link', 'Public links with live data', formatNumber(link.with_live_data)),
          fact(d, 'with_guests', 'Artifacts with guests', formatNumber(t.with_guests)),
          fact(d, 'active_guests', 'Active guests', formatNumber(t.active_guests)),
        ]
        return (
          <>
            <AsOf at={data.as_of} />
            <KpiTiles label="Artifact exposure" tiles={tiles} columns={4} />
            <SectionCard
              id="artifacts-outside"
              title="Open outside the company"
              titleAs="h3"
              meta={`Most read first, last ${data.window_days} days`}
              description={d.last_requested_change}
            >
              <FactStrip label="Outside access" facts={facts} />
              <IndexSection
                headless
                title="artifacts open outside the company"
                query={{ data: data.outside, isPending: false, isError: false, error: null }}
                search={{
                  label: 'Search exposed artifacts',
                  placeholder: 'Owner, email, artifact id or title',
                  value: draft,
                  onChange: setDraft,
                  server: true,
                }}
                empty={
                  <StateView
                    state="empty"
                    message="No artifact has a working public link or an active guest."
                  />
                }
                nothingFound="No exposed artifact matches this search."
                body={{
                  columns: outsideColumns(),
                  rowKey: (row) => row.artifact_id,
                  tableClassName: 'ds-table',
                  messages: {
                    loading: 'Loading exposed artifacts…',
                    empty: 'No artifact has a working public link or an active guest.',
                  },
                  rowActions: {
                    label: (row) => `More for ${row.title}`,
                    quick: (row) =>
                      row.level === 'public_link' ? (
                        <IconButton
                          label="Turn off public link"
                          variant="invisible"
                          size="icon-sm"
                          onClick={() => setTurningOff(row)}
                        >
                          <Link2Off />
                        </IconButton>
                      ) : null,
                    menu: (row) => [
                      ...(row.title_hidden
                        ? []
                        : [
                            {
                              label: 'Open artifact',
                              href: `/artifacts/${encodeURIComponent(row.artifact_id)}`,
                            },
                          ]),
                      ...(row.level === 'public_link'
                        ? [
                            {
                              label: 'Turn off public link',
                              danger: true,
                              onSelect: () => setTurningOff(row),
                            },
                          ]
                        : []),
                    ],
                  },
                }}
              />
              {data.outside_total > data.outside_page_size && (
                <Pager
                  label="Exposed artifact pages"
                  page={data.outside_page}
                  range={{
                    total: data.outside_total,
                    pageSize: data.outside_page_size,
                    noun: 'artifacts',
                  }}
                />
              )}
              <PublicLinkOff api={ctx.api} row={turningOff} onClose={() => setTurningOff(null)} />
            </SectionCard>
          </>
        )
      }}
    </Loaded>
  )
}

const IDENTITY_COLUMNS: Column<DataIdentity>[] = [
  {
    id: 'name',
    header: 'Data identity',
    col: { width: '240px' },
    cell: (row) => <OwnerName name={row.name} email={row.email} id={row.user_id} />,
  },
  {
    id: 'active',
    header: 'Account',
    cell: (row) => (row.active === false ? 'Deactivated' : null),
  },
  { id: 'artifacts', header: 'Artifacts served', cell: (row) => formatNumber(row.artifacts) },
  { id: 'groups', header: 'Groups in audience', cell: (row) => count(row.audience_groups) },
  { id: 'failing', header: 'Failing', cell: (row) => formatNumber(row.failing) },
  { id: 'success', header: 'Since last success', cell: (row) => age(row.last_success_age_s) },
]

function LiveDataPanel({ ctx }: { ctx: OverviewContext }) {
  const query = useSection(ctx.api, 'live_data', ctx.window)
  return (
    <Loaded query={query} name="live data">
      {(data: LiveDataSection) => {
        const d = data.definitions
        const t = data.tiles
        const tiles: KpiTile[] = [
          tile(d, 'none', 'No live data', formatNumber(t.none), 'static artifacts'),
          tile(d, 'shared', 'Shared data', formatNumber(t.shared), 'one account for every reader'),
          tile(d, 'viewer', 'Viewer data', formatNumber(t.viewer), "each reader's own access"),
          tile(
            d,
            'latest_attempt_failed',
            'Latest refresh failed',
            formatNumber(t.latest_attempt_failed),
            t.oldest_failing_success_age_s == null
              ? 'history not recorded yet'
              : `oldest success ${age(t.oldest_failing_success_age_s)} ago`,
          ),
        ]
        return (
          <>
            <AsOf at={data.as_of} />
            <KpiTiles label="Artifact live data" tiles={tiles} columns={4} />
            <SectionCard
              id="artifacts-identities"
              title="Data identities"
              titleAs="h3"
              meta={pluralize(data.identities_total, 'data identity', 'data identities')}
              description={d.identities}
            >
              <RecordTable<DataIdentity>
                noun="data identities"
                param="identity_q"
                rows={data.identities}
                columns={IDENTITY_COLUMNS}
                rowKey={(row) => row.user_id}
                searchText={(row) => [row.name ?? '', row.email ?? '', row.user_id]}
                empty="No shared-data artifact uses a data identity."
              />
            </SectionCard>
            <SectionCard
              id="artifacts-code-review"
              title="Code review"
              titleAs="h3"
              meta={
                data.code_review.oldest_held ? (
                  <>
                    Oldest held <Timestamp value={data.code_review.oldest_held} />
                  </>
                ) : (
                  'Nothing held'
                )
              }
              description={d.code_review}
            >
              <StateTable
                rows={stateRows(data.code_review.by_state)}
                map={REVIEW_STATES}
                noun="Versions"
                param="review"
                empty="No version has viewer data to check."
              />
            </SectionCard>
          </>
        )
      }}
    </Loaded>
  )
}

const TOP_COLUMNS: Column<TopRead>[] = [
  {
    id: 'title',
    header: 'Artifact',
    cell: (row) => (
      <ArtifactName id={row.artifact_id} title={row.title} hidden={row.title_hidden} />
    ),
  },
  { id: 'reads', header: 'Reads', cell: (row) => formatNumber(row.read_events) },
  {
    id: 'anonymous',
    header: 'Anonymous reads',
    cell: (row) => formatNumber(row.anonymous_read_events),
  },
]

interface SourceRow {
  source: string
  visits: number
}

const SOURCE_COLUMNS: Column<SourceRow>[] = [
  { id: 'source', header: 'Source', cell: (row) => row.source },
  { id: 'visits', header: 'Visits', cell: (row) => formatNumber(row.visits) },
]

function ReadingPanel({ ctx }: { ctx: OverviewContext }) {
  const query = useSection(ctx.api, 'reading', ctx.window)
  return (
    <Loaded query={query} name="reading">
      {(data: ReadingSection) => {
        const d = data.definitions
        const tiles: KpiTile[] = [
          tile(
            d,
            'visits',
            'Visits',
            formatNumber(data.visits),
            `${formatNumber(data.engaged_visits)} engaged`,
          ),
          tile(
            d,
            'visits',
            'Active time',
            data.median_active_s == null ? NOT_MEASURED : durationText(data.median_active_s * 1000),
            'median per visit',
          ),
          tile(
            d,
            'visits',
            'Scroll',
            data.median_scroll_pct == null
              ? NOT_MEASURED
              : formatPercent(data.median_scroll_pct / 100),
            'median per visit',
          ),
          tile(
            d,
            'published_never_read',
            'Never read',
            formatNumber(data.published_never_read),
            `created in the last ${data.window_days} days`,
          ),
        ]
        const facts: StripFact[] = [
          { label: 'Watches', value: formatNumber(data.watches) },
          { label: 'Follows', value: formatNumber(data.follows) },
          { label: 'Webhooks', value: formatNumber(data.webhooks) },
          { label: `Comments, last ${data.window_days} days`, value: formatNumber(data.comments) },
          {
            label: `Decisions, last ${data.window_days} days`,
            value: formatNumber(data.decisions),
          },
        ]
        return (
          <>
            <AsOf
              at={data.as_of}
              extra={
                <>
                  {' · '}
                  {data.visits_from ? (
                    <>
                      Visits kept since <Timestamp value={data.visits_from} /> (
                      {data.visits_retention_days
                        ? `pruned after ${formatNumber(data.visits_retention_days)} days`
                        : 'kept forever'}
                      )
                    </>
                  ) : (
                    'No visits recorded yet'
                  )}
                </>
              }
            />
            <KpiTiles label="Artifact reading" tiles={tiles} columns={4} />
            <SectionCard
              id="artifacts-follow-up"
              title="Watches, follows and discussion"
              titleAs="h3"
            >
              <FactStrip label="Watches, follows and discussion" facts={facts} />
            </SectionCard>
            <SectionCard
              id="artifacts-reads-weekly"
              title="Reads per week"
              titleAs="h3"
              description={d.read_events}
            >
              <Chart
                label={`Read events, named readers and guest readers per week, last ${data.window_days} days`}
                kind="bar"
                data={data.weekly}
                xKey="week"
                series={[
                  { dataKey: 'read_events', name: 'Read events', color: 1 },
                  { dataKey: 'named_readers', name: 'Named readers', color: 2 },
                  { dataKey: 'guest_readers', name: 'Guest readers', color: 3 },
                  { dataKey: 'anonymous_read_events', name: 'Anonymous read events', color: 4 },
                ]}
                empty="Nothing was read in this window."
              />
            </SectionCard>
            <SectionCard
              id="artifacts-top-read"
              title="Most read"
              titleAs="h3"
              description={d.top_read}
            >
              <RecordTable<TopRead>
                noun="artifacts"
                param="read_q"
                rows={data.top_read}
                columns={TOP_COLUMNS}
                rowKey={(row) => row.artifact_id}
                searchText={(row) => [row.title, row.artifact_id]}
                empty="Nothing was read in this window."
              />
            </SectionCard>
            <SectionCard id="artifacts-utm" title="Where visits came from" titleAs="h3">
              <RecordTable<SourceRow>
                noun="visit sources"
                param="source_q"
                rows={data.utm_sources}
                columns={SOURCE_COLUMNS}
                rowKey={(row) => row.source}
                searchText={(row) => [row.source]}
                empty="No visit in this window came through a tracked link."
              />
            </SectionCard>
          </>
        )
      }}
    </Loaded>
  )
}

function ServicesPanel({ ctx }: { ctx: OverviewContext }) {
  const query = useSection(ctx.api, 'services', ctx.window)
  return (
    <Loaded query={query} name="services">
      {(data: ServicesSection) => {
        const d = data.definitions
        const q = data.queue
        const probe = data.store_probe
        const tiles: KpiTile[] = [
          tile(
            d,
            'queued',
            'Previews waiting',
            formatNumber(q.queued),
            q.oldest_queued_age_s == null
              ? 'nothing waiting'
              : `oldest ${age(q.oldest_queued_age_s)}`,
          ),
          tile(d, 'running', 'Rendering', formatNumber(q.running), 'previews now'),
          tile(
            d,
            'failed_now',
            'Failed previews',
            formatNumber(data.failed_now),
            'current versions',
          ),
          tile(
            d,
            'heads_without_preview',
            'Without a preview',
            formatNumber(data.heads_without_preview),
            q.backfill_eta_s == null
              ? `${formatNumber(q.backfill_remaining)} left for the backfill, which is off`
              : `${formatNumber(q.backfill_remaining)} left for the backfill, about ${age(q.backfill_eta_s)}`,
          ),
        ]
        const facts: StripFact[] = [
          {
            label: 'Artifact store',
            value:
              probe == null ? (
                <StatusMark tone="unavailable" label="Could not be checked" />
              ) : probe.ok ? (
                'Reachable'
              ) : (
                <StatusMark tone="failed" label="Not reachable" />
              ),
          },
          fact(
            d,
            'blobs_pending_delete',
            'Files waiting for deletion',
            formatNumber(data.blobs_pending_delete),
          ),
        ]
        return (
          <>
            <AsOf at={data.as_of} extra={` · ${d.render_times}`} />
            <KpiTiles label="Artifact services" tiles={tiles} columns={4} />
            <SectionCard
              id="artifacts-previews"
              title="Failed previews"
              titleAs="h3"
              description={`Queue failed previews of current versions again, at most ${formatNumber(data.retry_cap)} at a time.`}
              actions={
                <RetryPreviews api={ctx.api} failed={data.failed_now} cap={data.retry_cap} />
              }
            >
              <FactStrip label="Storage" facts={facts} />
            </SectionCard>
            <SectionCard
              id="artifacts-render-jobs"
              title="Render jobs"
              titleAs="h3"
              meta={`Kept for ${formatNumber(data.render_jobs.retained_minutes)} minutes`}
              description={d.render_jobs}
            >
              <StateTable
                rows={stateRows(data.render_jobs.by_status)}
                map={JOB_STATES}
                noun="Jobs"
                param="jobs"
                empty={`No render job in the last ${formatNumber(data.render_jobs.retained_minutes)} minutes.`}
              />
            </SectionCard>
          </>
        )
      }}
    </Loaded>
  )
}

const PANELS: Record<SectionId, (props: { ctx: OverviewContext }) => ReactNode> = {
  attention: AttentionPanel,
  usage: UsagePanel,
  exposure: ExposurePanel,
  live_data: LiveDataPanel,
  reading: ReadingPanel,
  services: ServicesPanel,
}

export function overviewSections(ctx: OverviewContext): DetailSection[] {
  return [
    {
      id: 'overview',
      title: 'Overview',
      frame: false,
      meta: `“In window” figures count the last ${ctx.window} days`,
      actions: (
        <TimeRange
          label="Window"
          value={String(ctx.window)}
          options={WINDOWS.map((value) => ({
            value: String(value),
            label: `${value}d`,
            title: `Last ${value} days`,
          }))}
          onChange={(value) =>
            ctx.onWindowChange(WINDOWS.find((choice) => String(choice) === value) ?? 30)
          }
        />
      ),
      body: (
        <UrlTabs
          label="Artifacts overview"
          source={{ param: 'section' }}
          defaultTab="attention"
          resetParams={['page', 'q']}
          tabs={SECTIONS.map((id) => {
            const Panel = PANELS[id]
            return { id, title: TAB_TITLES[id], content: <Panel ctx={ctx} /> }
          })}
        />
      ),
    },
  ]
}
