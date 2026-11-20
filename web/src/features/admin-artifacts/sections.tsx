import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import {
  Chart,
  IndexBody,
  InfoTip,
  KpiTiles,
  ListRow,
  StateView,
  StatusMark,
  TimeRange,
  Timestamp,
  UrlTabs,
  formatBytes,
  formatNumber,
  formatPercent,
  type Column,
  type DetailSection,
  type KpiTile,
} from '../../patterns'
import { durationText } from '../../patterns/moment'
import { SectionCard } from '../../patterns/SectionCard'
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

export const NOT_MEASURED = 'not measured'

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

export function TryAgain({ onRetry }: { onRetry: () => void }) {
  return (
    <Button type="button" variant="secondary" onClick={onRetry}>
      Try again
    </Button>
  )
}

function useSection<S extends SectionId>(api: ApiClient, section: S, window: WindowDays) {
  return useQuery({
    queryKey: ['admin-artifacts', section, window],
    queryFn: () => adminArtifactsApi(api).section(section, window),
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
                  mark={
                    failed ? (
                      <StatusMark tone="unavailable" compact label="Could not be checked" />
                    ) : open ? (
                      <StatusMark tone="needs-you" compact />
                    ) : undefined
                  }
                  meta={
                    failed ? 'Could not be checked' : open ? formatNumber(row.count ?? 0) : 'None'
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
    cell: (row) => (
      <span className="tw:flex tw:flex-col">
        <strong>{row.name || row.email || row.user_id}</strong>
        {row.email && row.name && <small className="tw:text-muted-foreground">{row.email}</small>}
      </span>
    ),
  },
  {
    id: 'kind',
    header: 'Kind',
    cell: (row) => (row.kind === 'service_account' ? 'Service account' : 'Person'),
  },
  {
    id: 'state',
    header: 'State',
    cell: (row) => (row.state === 'deactivated' ? 'Deactivated' : 'Active'),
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
    header: 'Channel',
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
        const tiles: KpiTile[] = [
          tile(d, 'artifacts', 'Artifacts', formatNumber(t.artifacts), 'trashed included'),
          tile(d, 'trashed', 'Trashed', formatNumber(t.trashed), 'in the bin'),
          tile(d, 'versions', 'Versions', formatNumber(t.versions), 'artifact and page versions'),
          tile(
            d,
            'recorded_version_bytes',
            'Recorded version storage',
            formatBytes(t.recorded_version_bytes),
            'not the whole bucket',
          ),
          tile(d, 'owners', 'Owners', formatNumber(t.owners), 'people and service accounts'),
          tile(
            d,
            'created_in_window',
            'Created',
            formatNumber(t.created_in_window),
            `last ${data.window_days} days`,
          ),
          tile(
            d,
            'versions_in_window',
            'Versions published',
            formatNumber(t.versions_in_window),
            `last ${data.window_days} days`,
          ),
          tile(
            d,
            'personal_agent',
            'Personal artifact agent',
            formatNumber(data.personal_agent.enabled_people),
            `on · ${formatNumber(data.personal_agent.people_with_run)} with a run in the window`,
          ),
          tile(
            d,
            'by_kind',
            'Documents',
            formatNumber(data.by_kind.document),
            `${formatNumber(data.by_kind.sheet)} sheets · ${formatNumber(data.by_kind.space)} Spaces`,
          ),
        ]
        return (
          <>
            <AsOf at={data.as_of} />
            <KpiTiles label="Artifact usage" tiles={tiles} columns={3} />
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
              meta={`Top ${data.owners.length} of ${formatNumber(data.owners_total)} by storage`}
            >
              <IndexBody<UsageOwner>
                columns={OWNER_COLUMNS}
                rows={data.owners}
                rowKey={(row) => row.user_id}
                state={data.owners.length ? 'ready' : 'empty'}
                tableClassName="ds-table"
                messages={{ loading: 'Loading owners…', empty: 'No artifacts yet.' }}
              />
            </SectionCard>
            <SectionCard
              id="artifacts-surfaces"
              title="Publish surface"
              titleAs="h3"
              meta={defined(
                d,
                'surface_coverage_pct',
                `Coverage ${data.surface_coverage_pct == null ? NOT_MEASURED : `${formatNumber(data.surface_coverage_pct)}%`} · last ${data.window_days} days`,
              )}
              description={d.surfaces}
            >
              <IndexBody<UsageSurface>
                columns={SURFACE_COLUMNS}
                rows={data.surfaces}
                rowKey={surfaceKey}
                state={data.surfaces.length ? 'ready' : 'empty'}
                tableClassName="ds-table"
                messages={{
                  loading: 'Loading publish surfaces…',
                  empty: 'No version was published in this window.',
                }}
              />
            </SectionCard>
          </>
        )
      }}
    </Loaded>
  )
}

function TitleCell({ title, hidden }: { title: string; hidden: boolean }) {
  return hidden ? (
    <span className="tw:text-muted-foreground">{title}</span>
  ) : (
    <strong>{title}</strong>
  )
}

function outsideColumns(): Column<OutsideArtifact>[] {
  return [
    {
      id: 'title',
      header: 'Artifact',
      cell: (row) => <TitleCell title={row.title} hidden={row.title_hidden} />,
    },
    {
      id: 'owner',
      header: 'Owner',
      cell: (row) => row.owner_name || row.owner_email || row.owner_user_id,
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
  const query = useSection(ctx.api, 'exposure', ctx.window)
  return (
    <Loaded query={query} name="exposure">
      {(data: ExposureSection) => {
        const d = data.definitions
        const t = data.tiles
        const link = t.public_link_active
        const tiles: KpiTile[] = [
          tile(d, 'private', 'Private', formatNumber(t.private), 'only the owner'),
          tile(
            d,
            'groups_or_people',
            'Groups or people',
            formatNumber(t.groups_or_people),
            'shared by name',
          ),
          tile(d, 'instance', 'Everyone', formatNumber(t.instance), 'the whole instance'),
          tile(
            d,
            'public_link',
            'Public link',
            formatNumber(link.total),
            `${formatNumber(link.without_password)} without a password · ${formatNumber(link.with_live_data)} with live data`,
          ),
          tile(
            d,
            'with_guests',
            'With guests',
            formatNumber(t.with_guests),
            `${formatNumber(t.active_guests)} active guests`,
          ),
        ]
        return (
          <>
            <AsOf at={data.as_of} />
            <KpiTiles label="Artifact exposure" tiles={tiles} columns={3} />
            <SectionCard
              id="artifacts-outside"
              title="Open outside the company"
              titleAs="h3"
              meta={`Top ${data.outside.length} of ${formatNumber(data.outside_total)} by reads in the last ${data.window_days} days`}
              description={d.last_requested_change}
            >
              <IndexBody<OutsideArtifact>
                columns={outsideColumns()}
                rows={data.outside}
                rowKey={(row) => row.artifact_id}
                state={data.outside.length ? 'ready' : 'empty'}
                tableClassName="ds-table"
                messages={{
                  loading: 'Loading exposed artifacts…',
                  empty: 'No artifact has a working public link or an active guest.',
                }}
                rowActions={{
                  label: (row) => `Actions for ${row.title}`,
                  quick: (row) =>
                    row.level === 'public_link' ? <PublicLinkOff api={ctx.api} row={row} /> : null,
                }}
              />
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
    cell: (row) => row.name || row.email || row.user_id,
  },
  {
    id: 'active',
    header: 'Account',
    cell: (row) => (row.active === false ? 'Deactivated' : 'Active'),
  },
  { id: 'artifacts', header: 'Artifacts served', cell: (row) => formatNumber(row.artifacts) },
  { id: 'groups', header: 'Groups in audience', cell: (row) => count(row.audience_groups) },
  { id: 'failing', header: 'Failing', cell: (row) => formatNumber(row.failing) },
  { id: 'success', header: 'Since last success', cell: (row) => age(row.last_success_age_s) },
]

const REVIEW_WORDS: Record<string, string> = {
  pending: 'Waiting for the check',
  approved: 'Approved',
  flagged: 'Flagged',
  needs_admin: 'Held for an admin',
  error: 'Check failed',
}

function LiveDataPanel({ ctx }: { ctx: OverviewContext }) {
  const query = useSection(ctx.api, 'live_data', ctx.window)
  return (
    <Loaded query={query} name="live data">
      {(data: LiveDataSection) => {
        const d = data.definitions
        const t = data.tiles
        const review = Object.entries(data.code_review.by_state)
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
              ? 'no history in phase 1'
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
              meta={`${formatNumber(data.identities_total)} service accounts and people`}
              description={d.identities}
            >
              <IndexBody<DataIdentity>
                columns={IDENTITY_COLUMNS}
                rows={data.identities}
                rowKey={(row) => row.user_id}
                state={data.identities.length ? 'ready' : 'empty'}
                tableClassName="ds-table"
                messages={{
                  loading: 'Loading data identities…',
                  empty: 'No shared-data artifact uses a data identity.',
                }}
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
              <KpiTiles
                label="Versions by code review state"
                tiles={
                  review.length
                    ? review.map(([state, versions]) => ({
                        label: REVIEW_WORDS[state] ?? state,
                        value: formatNumber(versions),
                        footnote: 'versions',
                      }))
                    : [
                        {
                          label: 'Versions checked',
                          value: '0',
                          footnote: 'no viewer-data version',
                        },
                      ]
                }
                columns={4}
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
    cell: (row) => <TitleCell title={row.title} hidden={row.title_hidden} />,
  },
  { id: 'reads', header: 'Reads', cell: (row) => formatNumber(row.read_events) },
  {
    id: 'anonymous',
    header: 'Anonymous reads',
    cell: (row) => formatNumber(row.anonymous_read_events),
  },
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
              : `${formatNumber(data.median_scroll_pct)}%`,
            'median per visit',
          ),
          tile(
            d,
            'published_never_read',
            'Never read',
            formatNumber(data.published_never_read),
            `created in the last ${data.window_days} days`,
          ),
          {
            label: 'Watches and follows',
            value: formatNumber(data.watches),
            footnote: `${formatNumber(data.follows)} follows · ${formatNumber(data.webhooks)} webhooks`,
          },
          {
            label: 'Comments and decisions',
            value: formatNumber(data.comments),
            footnote: `${formatNumber(data.decisions)} decisions in the window`,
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
            <KpiTiles label="Artifact reading" tiles={tiles} columns={3} />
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
              <IndexBody<TopRead>
                columns={TOP_COLUMNS}
                rows={data.top_read}
                rowKey={(row) => row.artifact_id}
                state={data.top_read.length ? 'ready' : 'empty'}
                tableClassName="ds-table"
                messages={{
                  loading: 'Loading the most read…',
                  empty: 'Nothing was read in this window.',
                }}
              />
            </SectionCard>
            {data.utm_sources.length > 0 && (
              <SectionCard id="artifacts-utm" title="Where visits came from" titleAs="h3">
                <KpiTiles
                  label="Visits by source"
                  tiles={data.utm_sources.map((row) => ({
                    label: row.source,
                    value: formatNumber(row.visits),
                    footnote: 'visits',
                  }))}
                  columns={4}
                />
              </SectionCard>
            )}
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
        const jobs = Object.entries(data.render_jobs.by_status)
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
              ? 'backfill is off'
              : `about ${age(q.backfill_eta_s)} at ${formatNumber(q.backfill_per_hour)} an hour`,
          ),
          tile(d, 'render_times', 'Render times', NOT_MEASURED, 'not measured in Agnes yet'),
          {
            label: 'Artifact store',
            value:
              probe == null ? 'Could not be checked' : probe.ok ? 'Reachable' : 'Not reachable',
            footnote: probe?.error ?? 'last check',
          },
          tile(
            d,
            'blobs_pending_delete',
            'Files to delete',
            formatNumber(data.blobs_pending_delete),
            'queued for deletion',
          ),
        ]
        return (
          <>
            <AsOf at={data.as_of} />
            <KpiTiles label="Artifact services" tiles={tiles} columns={3} />
            <SectionCard
              id="artifacts-previews"
              title="Failed previews"
              titleAs="h3"
              description="Queue failed previews of current versions again, at most 500 at a time."
              actions={<RetryPreviews api={ctx.api} failed={data.failed_now} />}
            >
              <p className="tw:text-sm tw:text-muted-foreground">
                {data.failed_now
                  ? `${formatNumber(data.failed_now)} current versions have a failed preview.`
                  : 'No current version has a failed preview.'}
              </p>
            </SectionCard>
            <SectionCard
              id="artifacts-render-jobs"
              title="Render jobs"
              titleAs="h3"
              meta={`Kept for ${formatNumber(data.render_jobs.retained_minutes)} minutes`}
              description={d.render_jobs}
            >
              <KpiTiles
                label="Render jobs by status"
                tiles={
                  jobs.length
                    ? jobs.map(([status, jobsCount]) => ({
                        label: status,
                        value: formatNumber(jobsCount),
                        footnote: 'jobs',
                      }))
                    : [
                        {
                          label: 'Render jobs',
                          value: '0',
                          footnote: `none in the last ${formatNumber(data.render_jobs.retained_minutes)} minutes`,
                        },
                      ]
                }
                columns={4}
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
          tabs={SECTIONS.map((id) => {
            const Panel = PANELS[id]
            return { id, title: TAB_TITLES[id], content: <Panel ctx={ctx} /> }
          })}
        />
      ),
    },
  ]
}
