import {
  AppLink,
  Chart,
  FactList,
  IndexBody,
  KpiTiles,
  StatusMark,
  TimeRange,
  Timestamp,
  TitleCell,
  dateTime,
  momentText,
  type Column,
  type DetailSection,
  type KpiTile,
  type TimeRangeOption,
} from '../../patterns'
import type { StatusTone } from '../../patterns/statusWords'
import { Button } from '@keboola/design'
import { currentBrand } from '../../brand'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { AssignIdentityDialog, SUGGESTION_REASON } from './AssignIdentity'
import {
  HEALTH_WINDOWS,
  type HealthPoint,
  type HealthWindow,
  type RejectedToken,
  type RequiredPerson,
  type TelemetryHealth,
  type UnassignedIdentity,
} from './api'
import { OUTCOME_WORDS, duration, percent, seconds } from './format'
import { pluralize } from '../../patterns/pluralize'
import { formatNumber } from '../../patterns/numberFormat'

const WINDOW_LABELS: Record<HealthWindow, { label: string; title: string }> = {
  '1h': { label: '1h', title: 'Last hour' },
  '24h': { label: '24h', title: 'Last 24 hours' },
  '7d': { label: '7d', title: 'Last 7 days' },
  '30d': { label: '30d', title: 'Last 30 days' },
}

export const WINDOW_OPTIONS: TimeRangeOption<HealthWindow>[] = HEALTH_WINDOWS.map((value) => ({
  value,
  ...WINDOW_LABELS[value],
}))

const VERDICT: Record<TelemetryHealth['verdict']['state'], { tone: StatusTone; label: string }> = {
  refusing: { tone: 'failed', label: 'Refusing requests' },
  missing_events: { tone: 'failed', label: 'Events missing' },
  near_limit: { tone: 'needs-you', label: 'Close to the limit' },
  ok: { tone: 'ready', label: 'Nothing refused' },
}

const REFUSED_GROUP = ['busy', 'db_unavailable', 'inbox_full', 'too_large', 'undecodable']
const LEFT_GROUP = ['client_gone_stored', 'client_gone_lost']

function sum(outcomes: Record<string, number>, names: string[]): number {
  return names.reduce((total, name) => total + (outcomes[name] ?? 0), 0)
}

function label(point: HealthPoint, window: HealthWindow, now: Date): string {
  return window === '7d' || window === '30d'
    ? dateTime(point.bucket, now)
    : momentText(point.bucket, now, { withDay: true })
}

export interface HealthContext {
  api: ApiClient
  window: HealthWindow
  onWindowChange: (window: HealthWindow) => void
}

function VerdictBlock({ report }: { report: TelemetryHealth }) {
  const verdict = VERDICT[report.verdict.state]
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <StatusMark tone={verdict.tone} label={verdict.label} size="md" />
      <p className="tw:m-0 tw:text-base tw:font-medium">{report.verdict.headline}</p>
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{report.verdict.detail}</p>
      <FactList
        wrapLabels
        facts={[
          ...report.verdict.evidence.map((item) => ({
            key: item.code,
            label: item.text,
            value: item.count > 0 ? formatNumber(item.count) : undefined,
          })),
          {
            key: 'loss',
            label: 'Missing events measured',
            value: report.verdict.loss_measured ? 'Yes' : 'Not yet',
          },
        ]}
      />
    </div>
  )
}

function requestTiles(report: TelemetryHealth): KpiTile[] {
  const outcomes = Object.fromEntries(
    report.requests.by_outcome.map((row) => [row.outcome, row.requests]),
  )
  const total = report.requests.total
  const refused = report.requests.refused
  const left = sum(outcomes, LEFT_GROUP)
  return [
    {
      label: 'Requests counted',
      value: formatNumber(total),
      footnote: `${report.requests.by_signal.map((row) => `${row.signal} ${formatNumber(row.requests)}`).join(' · ') || 'none yet'}`,
    },
    {
      label: 'Refused',
      value: formatNumber(refused),
      footnote: total
        ? `${percent(refused / total)} of requests, not counting unauthorized`
        : 'of requests, not counting unauthorized',
    },
    {
      label: 'Client left',
      value: formatNumber(left),
      footnote: `${formatNumber(outcomes.client_gone_stored ?? 0)} stored · ${formatNumber(outcomes.client_gone_lost ?? 0)} not confirmed`,
    },
    {
      label: 'Refused as unauthorized',
      value: formatNumber(outcomes.unauthorized ?? 0),
      footnote: 'no token the server accepts, see below',
    },
  ]
}

function RequestsBlock({ report, window }: { report: TelemetryHealth; window: HealthWindow }) {
  const now = new Date(report.generated_at)
  const data = report.series.map((point) => ({
    label: label(point, window, now),
    accepted: point.outcomes.accepted ?? 0,
    refused: sum(point.outcomes, REFUSED_GROUP),
    left: sum(point.outcomes, LEFT_GROUP),
    unauthorized: point.outcomes.unauthorized ?? 0,
  }))
  const outcomes = report.requests.by_outcome
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <KpiTiles label="Requests in the period" tiles={requestTiles(report)} columns={4} />
      <Chart
        kind="bar"
        stacked
        data={data}
        xKey="label"
        series={[
          { dataKey: 'accepted', name: 'Accepted', color: 1 },
          { dataKey: 'refused', name: 'Refused', color: 4 },
          { dataKey: 'left', name: 'Client left', color: 3 },
          { dataKey: 'unauthorized', name: 'Token refused', color: 5 },
        ]}
        valueFormatter={(value) => formatNumber(value)}
        empty="No requests were counted in this period."
      />
      {outcomes.length > 0 && (
        <FactList
          layout="grid"
          facts={outcomes.map((row) => ({
            key: row.outcome,
            label: OUTCOME_WORDS[row.outcome] ?? row.outcome,
            value: `${formatNumber(row.requests)} · ${percent(row.share)}`,
          }))}
        />
      )}
    </div>
  )
}

function headroomTiles(report: TelemetryHealth): KpiTile[] {
  const h = report.headroom
  const wait =
    h.wait.p95_ms === null
      ? '—'
      : `${h.wait.p95_over ? 'over' : 'within'} ${duration(h.wait.p95_ms)}`
  const ingest =
    h.ingest.p95_ms === null
      ? '—'
      : `${h.ingest.p95_over ? 'over' : 'within'} ${duration(h.ingest.p95_ms)}`
  return [
    {
      label: 'Busiest the slots got',
      value: percent(h.utilisation.peak),
      footnote: `of ${h.slots_per_process} slots in the busiest process · week peak ${percent(h.week.utilisation_peak)}`,
    },
    {
      label: 'Wait for a slot',
      value: wait,
      footnote: `95 % of requests · longest ${duration(h.wait.max_ms)} of ${duration(h.wait_limit_ms)} allowed`,
    },
    {
      label: 'Time to store a batch',
      value: ingest,
      footnote: `95 % of requests · longest ${duration(h.ingest.max_ms)} · week longest ${duration(h.week.ingest_ms_max)}`,
    },
    {
      label: 'Requests per minute',
      value: String(h.requests_per_minute.mean),
      footnote: `mean · peak ${formatNumber(h.requests_per_minute.peak)} · week peak ${formatNumber(h.week.requests_per_minute_peak)}`,
    },
    {
      label: 'Minutes close to the limit',
      value: formatNumber(h.hot_minutes),
      footnote: `slots at least ${percent(h.thresholds.utilisation)} busy or a ${duration(h.thresholds.wait_ms)} wait`,
    },
    {
      label: 'Waiting on a database lock',
      value: formatNumber(h.lock_waits.peak_waiters),
      footnote: h.lock_waits.minutes
        ? `backends at most · longest ${duration(h.lock_waits.longest_ms)} · ${h.lock_waits.minutes} min`
        : 'backends at most · none seen',
    },
  ]
}

function HeadroomBlock({ report, window }: { report: TelemetryHealth; window: HealthWindow }) {
  const now = new Date(report.generated_at)
  const threshold = Math.round(report.headroom.thresholds.utilisation * 100)
  const data = report.series.map((point) => ({
    label: label(point, window, now),
    utilisation: Math.round(point.utilisation * 100),
    limit: threshold,
  }))
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <KpiTiles label="Headroom in the period" tiles={headroomTiles(report)} columns={3} />
      <Chart
        kind="line"
        data={data}
        xKey="label"
        series={[
          { dataKey: 'utilisation', name: 'Slots busy, busiest process (%)', color: 1 },
          { dataKey: 'limit', name: `Close to the limit (${threshold} %)`, color: 4 },
        ]}
        valueFormatter={(value) => `${value} %`}
        empty="No requests were counted in this period."
      />
    </div>
  )
}

function freshnessTiles(report: TelemetryHealth): KpiTile[] {
  const f = report.freshness
  return [
    {
      label: 'Reports include everything until',
      value: <Timestamp value={f.reports_current_until} />,
      footnote: f.sessions_behind
        ? `${pluralize(f.sessions_behind, 'session')} received but not yet in the reports`
        : 'every session received is in the reports',
    },
    {
      label: 'Projection jobs waiting',
      value: formatNumber(f.queued_jobs),
      footnote: `${formatNumber(f.running_jobs)} running`,
    },
    {
      label: 'Past their scheduled time',
      value: seconds(f.overdue_seconds),
      footnote: `the oldest due job · behind from ${seconds(f.thresholds.overdue_seconds)}`,
    },
    {
      label: 'Projections failed',
      value: formatNumber(f.failed_jobs_in_period),
      footnote: 'in the period',
    },
  ]
}

const userHref = (id: string) => `/admin/users/${encodeURIComponent(id)}`

const PERSON_COLUMNS: Column<RequiredPerson>[] = [
  {
    id: 'person',
    header: 'Person',
    cell: (row) => (
      <TitleCell
        href={userHref(row.user_id)}
        title={row.name || row.email}
        description={row.name ? row.email : null}
      />
    ),
  },
  {
    id: 'last',
    header: 'Last telemetry',
    cell: (row) => <Timestamp value={row.last_telemetry_at} empty="Never" />,
  },
]

const IDENTITY_COLUMNS: Column<UnassignedIdentity>[] = [
  { id: 'kind', header: 'Kind', cell: (row) => row.kind },
  { id: 'value', header: 'Identity', cell: (row) => row.value },
  {
    id: 'hint',
    header: 'Identity hint',
    cell: (row) =>
      [
        row.hint_user_email && `user.email ${row.hint_user_email}`,
        row.hint_agnes_user && `agnes.user ${row.hint_agnes_user}`,
      ]
        .filter(Boolean)
        .join(', ') || '—',
  },
  {
    id: 'suggested',
    header: 'Suggested account',
    cell: (row) =>
      row.suggestion ? (
        <TitleCell
          href={userHref(row.suggestion.user_id)}
          title={row.suggestion.name || row.suggestion.email}
          description={SUGGESTION_REASON[row.suggestion.reason].short}
        />
      ) : (
        '—'
      ),
  },
  { id: 'sessions', header: 'Sessions in the period', cell: (row) => formatNumber(row.sessions) },
  { id: 'seen', header: 'Last seen', cell: (row) => <Timestamp value={row.last_seen_at} /> },
]

const TOKEN_COLUMNS: Column<RejectedToken>[] = [
  {
    id: 'owner',
    header: 'Owner',
    cell: (row) =>
      row.user_id ? (
        <AppLink href={userHref(row.user_id)}>{row.user_email || row.user_id}</AppLink>
      ) : (
        'Unknown'
      ),
  },
  { id: 'token', header: 'Token', cell: (row) => row.token_name || row.token_id || '—' },
  { id: 'reason', header: 'Why it is refused', cell: (row) => row.reason_text },
  {
    id: 'client',
    header: 'Client',
    cell: (row) =>
      `${row.user_agent || 'Not sent'}${row.user_agents > 1 ? ` and ${formatNumber(row.user_agents - 1)} more` : ''}`,
  },
  { id: 'requests', header: 'Requests', cell: (row) => formatNumber(row.requests) },
  { id: 'seen', header: 'Last seen', cell: (row) => <Timestamp value={row.last_seen_at} /> },
]

function RequiredBlock({ report }: { report: TelemetryHealth }) {
  const required = report.coverage.required
  const senders = report.coverage.senders
  const tiles: KpiTile[] = [
    {
      label: 'People who sent',
      value: formatNumber(senders.sent),
      footnote: 'in the period, anyone with an account',
    },
    {
      label: 'New senders',
      value: formatNumber(senders.new_senders),
      footnote: 'first session of any kind, telemetry or upload, arrived in the period',
    },
    ...(required.people > 0
      ? [
          {
            label: 'Required people who sent',
            value: `${formatNumber(required.sent)} of ${formatNumber(required.people)}`,
            footnote: 'in the period',
          },
          {
            label: 'Never sent',
            value: formatNumber(required.never_sent),
            footnote: `${formatNumber(required.quiet)} sent earlier but not in the period`,
          },
        ]
      : []),
  ]
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <KpiTiles label="Who sent in the period" tiles={tiles} columns={4} />
      {!required.configured && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Nobody is required to send session telemetry, so “who has not sent yet” has no answer.
          Name the groups in <code>{required.setting}</code> in server settings.
        </p>
      )}
      {required.configured && required.people === 0 && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          {required.groups.map((group) => group.label ?? group.name).join(', ')} has no members, so
          “who has not sent yet” has no answer. Add people to the group, or name another one in{' '}
          <code>{required.setting}</code>.
        </p>
      )}
      {required.never_sent_people.length > 0 && (
        <IndexBody<RequiredPerson>
          columns={PERSON_COLUMNS}
          rows={required.never_sent_people}
          rowKey={(row) => row.user_id}
          state="ready"
          tableClassName="ds-table"
          messages={{ loading: 'Loading…', empty: 'Everyone required has sent.' }}
        />
      )}
    </div>
  )
}

function identityColumns(identities: UnassignedIdentity[]): Column<UnassignedIdentity>[] {
  const hinted = identities.some((row) => row.hint_user_email || row.hint_agnes_user)
  const suggested = identities.some((row) => row.suggestion)
  return IDENTITY_COLUMNS.filter(
    (column) => (column.id !== 'hint' || hinted) && (column.id !== 'suggested' || suggested),
  )
}

function WithoutAccountBlock({ report, api }: { report: TelemetryHealth; api: ApiClient }) {
  const nobody = report.coverage.sessions_without_account
  const [assigning, setAssigning] = useState<UnassignedIdentity | null>(null)
  const blocked =
    nobody.assign === 'needs_transcript_access'
      ? 'Assigning an identity needs transcript access'
      : undefined
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <KpiTiles
        label="Sessions without an account"
        columns={3}
        tiles={[
          {
            label: 'Sessions in the period',
            value: formatNumber(nobody.sessions_in_period),
            footnote: 'count toward nobody until an identity is assigned',
          },
          {
            label: 'Without any identity',
            value: formatNumber(nobody.sessions_in_period_without_identity),
            footnote: 'sent with a shared token and nothing to tell who',
          },
          {
            label: 'In all',
            value: formatNumber(nobody.sessions_total),
            footnote: 'sessions that count toward nobody',
          },
        ]}
      />
      {nobody.identities.length > 0 && (
        <IndexBody<UnassignedIdentity>
          columns={identityColumns(nobody.identities)}
          rows={nobody.identities}
          rowKey={(row) => row.id}
          state="ready"
          tableClassName="ds-table"
          messages={{ loading: 'Loading…', empty: 'No identity without an account.' }}
          {...(nobody.assign && {
            rowActions: {
              label: (row) => `Actions for ${row.value}`,
              quick: (row) => (
                <Button
                  variant="secondary"
                  size="small"
                  aria-label={`Assign ${row.value}`}
                  disabled={blocked !== undefined}
                  disabledReason={blocked}
                  onClick={() => setAssigning(row)}
                >
                  Assign
                </Button>
              ),
            },
          })}
        />
      )}
      {assigning && (
        <AssignIdentityDialog api={api} identity={assigning} onClose={() => setAssigning(null)} />
      )}
    </div>
  )
}

function RejectedBlock({ report }: { report: TelemetryHealth }) {
  const rejected = report.coverage.rejected
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <IndexBody<RejectedToken>
        columns={TOKEN_COLUMNS}
        rows={rejected.tokens}
        rowKey={(row) =>
          `${row.token_id}-${row.user_id}-${row.reason}-${row.scheme}-${row.user_agent}`
        }
        state={rejected.tokens.length > 0 ? 'ready' : 'empty'}
        tableClassName="ds-table"
        messages={{
          loading: 'Loading…',
          empty: 'No token was refused in this period.',
        }}
      />
      {rejected.by_reason.length > 0 && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Refused as unauthorized:{' '}
          {rejected.by_reason
            .map((row) => `${row.reason_text} ${formatNumber(row.requests)}`)
            .join(', ')}
          .
        </p>
      )}
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        {formatNumber(rejected.identified_requests)} requests came from a known token and{' '}
        {formatNumber(rejected.anonymous_requests)} from a token the server cannot read or none at
        all.
      </p>
    </div>
  )
}

function withoutAccountFooter(
  assign: TelemetryHealth['coverage']['sessions_without_account']['assign'],
) {
  if (assign === 'needs_transcript_access') return undefined
  return (
    <>
      {assign ? 'Also: ' : 'Assign an identity to a person with '}
      <code>agnes admin telemetry identities --unassigned</code> and{' '}
      <code>agnes admin telemetry assign</code>.
    </>
  )
}

export function healthSections(report: TelemetryHealth, context: HealthContext): DetailSection[] {
  const { api, window, onWindowChange } = context
  return [
    {
      id: 'verdict',
      title: 'Verdict',
      frame: false,
      meta: (
        <>
          The sections below cover these minutes:{' '}
          <Timestamp value={report.period.since} mode="absolute" /> to{' '}
          <Timestamp value={report.period.until} mode="absolute" />. Report freshness shows the
          state now, and the “In all” count of sessions without an account covers all time.
        </>
      ),
      actions: <TimeRange value={window} options={WINDOW_OPTIONS} onChange={onWindowChange} />,
      body: <VerdictBlock report={report} />,
    },
    {
      id: 'requests',
      title: 'Requests the receiver answered',
      meta: 'Counted per minute by the receiver itself, whether or not this page is switched on',
      body: <RequestsBlock report={report} window={window} />,
      footer: (
        <>
          Also: <code>agnes admin telemetry health</code>. A refused request is retried by the
          client, so refused is not the same as lost.
        </>
      ),
    },
    {
      id: 'headroom',
      frame: false,
      title: 'Headroom',
      meta: 'How close the receiver is to the point where it starts refusing',
      body: <HeadroomBlock report={report} window={window} />,
      footer: `Close to the limit: a process has its slots at least ${percent(report.headroom.thresholds.utilisation)} busy, or a request waits over ${duration(report.headroom.thresholds.wait_ms)} for one, in ${report.headroom.thresholds.minutes} or more minutes of the period.`,
    },
    {
      id: 'freshness',
      frame: false,
      title: 'Report freshness',
      meta: 'The state now, not the period: how far the usage reports are behind what was received',
      body: <KpiTiles label="Report freshness" tiles={freshnessTiles(report)} columns={4} />,
    },
    {
      id: 'coverage',
      title: 'Coverage',
      meta: 'Who sent session telemetry in the period',
      body: <RequiredBlock report={report} />,
      footer: (
        <>
          The people required to send and the people who went quiet have their own views:{' '}
          <code>agnes admin telemetry required</code>, and the Telemetry gone quiet section on{' '}
          <AppLink href="/admin/telemetry">Telemetry</AppLink>.
        </>
      ),
    },
    {
      id: 'without-account',
      frame: false,
      title: 'Sessions without an account',
      meta: 'Data that arrived but counts toward nobody',
      body: <WithoutAccountBlock report={report} api={api} />,
      footer: withoutAccountFooter(report.coverage.sessions_without_account.assign),
    },
    {
      id: 'rejected-tokens',
      title: 'Tokens the server refuses',
      meta: 'A client that keeps sending with a token that expired, was revoked or is the wrong kind',
      body: <RejectedBlock report={report} />,
    },
    {
      id: 'blind-spots',
      title: 'What this page cannot see',
      meta: `A green page never claims more than ${currentBrand().full} knows`,
      body: (
        <div className="tw:flex tw:flex-col tw:gap-3">
          {report.blind_spots.map((spot) => (
            <p key={spot.title} className="tw:m-0 tw:text-sm">
              <strong>{spot.title}.</strong> {spot.text}
            </p>
          ))}
        </div>
      ),
    },
  ]
}
