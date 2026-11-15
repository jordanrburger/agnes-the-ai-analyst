import { AppLink, FactList, StatusMark, Timestamp, type Fact } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { settingHref } from './DirectorySettings'
import {
  DEPARTURE_GRACE_SETTING,
  PERSONIO,
  SCIM,
  hrSourceHref,
  intervalOf,
  isHrKind,
  kindLabel,
  lastErrorText,
  nextStep,
  type HrSourceConfig,
} from './hrSources'
import {
  settingsHref,
  type DirectorySyncProvider,
  type DirectorySyncState,
  type DirectorySyncStatus,
} from './syncModel'

export const SYNC_SETTING = 'directory.sync.enabled'

function when(value: string | null | undefined) {
  return value ? <Timestamp value={value} /> : 'Never'
}

export function intervalText(minutes: number): string {
  if (minutes % 1440 === 0) return minutes === 1440 ? 'Every day' : `Every ${minutes / 1440} days`
  if (minutes % 60 === 0) return minutes === 60 ? 'Every hour' : `Every ${minutes / 60} hours`
  return `Every ${pluralize(minutes, 'minute')}`
}

export function ageText(seconds: number): string {
  if (seconds < 90) return 'a moment ago'
  const minutes = Math.round(seconds / 60)
  if (minutes < 90) return `${pluralize(minutes, 'minute')} ago`
  const hours = Math.round(minutes / 60)
  if (hours < 48) return `${pluralize(hours, 'hour')} ago`
  return `${pluralize(Math.round(hours / 24), 'day')} ago`
}

function providerFacts(row: DirectorySyncProvider): Fact[] {
  const facts: Fact[] = [
    { label: 'Last read', value: when(row.last_run_at) },
    { label: 'Last sweep', value: when(row.last_sweep_at) },
    { label: 'Schedule', value: intervalText(row.interval_minutes) },
  ]
  if (row.cursor_age_seconds !== null && row.cursor_age_seconds !== undefined)
    facts.push({ label: 'Changes read', value: ageText(row.cursor_age_seconds) })
  facts.push({
    label: 'People',
    value: `${pluralize(row.counts.people, 'person', 'people')}${
      row.counts.stale > 0 ? `, ${formatNumber(row.counts.stale)} not reported lately` : ''
    }`,
  })
  if (row.counts.departures_pending > 0)
    facts.push({
      label: 'Leaving',
      value: `${pluralize(row.counts.departures_pending, 'person', 'people')} inside the grace period`,
    })
  if (row.counts.unmatched > 0)
    facts.push({
      label: 'Unmatched',
      value: (
        <>
          {pluralize(row.counts.unmatched, 'person', 'people')} to link ·{' '}
          <AppLink href="/admin/directory?tab=review#unmatched">Open Review</AppLink>
        </>
      ),
    })
  if (row.scope === 'missing')
    facts.push({
      label: 'Permission',
      value: (
        <>
          <StatusMark quiet tone="needs-you" /> Grant {row.missing_scope ?? 'the read permission'} ·{' '}
          <AppLink href={settingsHref(row.provider)}>Open settings</AppLink>
        </>
      ),
    })
  if (row.last_error)
    facts.push({
      label: 'Last error',
      value: (
        <>
          <StatusMark quiet tone="failed" /> {row.last_error_message ?? row.hint ?? row.last_error}
          {row.last_error_at && (
            <>
              {' · '}
              <Timestamp value={row.last_error_at} />
            </>
          )}
        </>
      ),
    })
  return facts
}

function latest(status: DirectorySyncStatus): string | null {
  const stamps = status.providers
    .filter((row) => row.configured && row.last_sweep_at)
    .map((row) => row.last_sweep_at as string)
  if (stamps.length === 0) return null
  return stamps.reduce((a, b) => (Date.parse(a) >= Date.parse(b) ? a : b))
}

function overviewFacts(status: DirectorySyncStatus, graceDays: number | null): Fact[] {
  const overview: Fact[] = []
  const intervals = [
    ...new Set(status.providers.filter((row) => row.configured).map((row) => row.interval_minutes)),
  ]
  if (intervals.length === 1)
    overview.push({ label: 'Schedule', value: intervalText(intervals[0]!) })
  const sweep = latest(status)
  if (sweep) overview.push({ label: 'Last sweep', value: when(sweep) })
  if (graceDays !== null)
    overview.push({
      label: 'Departure grace',
      value: (
        <>
          {pluralize(graceDays, 'day')} ·{' '}
          <AppLink href={settingHref(DEPARTURE_GRACE_SETTING)}>Change</AppLink>
        </>
      ),
    })
  return overview
}

function hrFacts(config: HrSourceConfig): Fact[] {
  const facts: Fact[] = []
  if (config.kind === SCIM) {
    facts.push({
      label: 'Last push',
      value: when(config.last_event_at ?? config.last_sweep_at),
    })
    facts.push({
      label: 'Users pushed',
      value: config.scim_users ? pluralize(config.scim_users, 'user') : 'None yet',
    })
  } else {
    facts.push({ label: 'Last read', value: when(config.last_sweep_at) })
    const every = intervalOf(config)
    facts.push({
      label: 'Schedule',
      value:
        every !== null
          ? intervalText(every)
          : config.delivery === 'daily'
            ? 'Once a day'
            : 'Webhooks, plus a daily check',
    })
    if (config.kind === PERSONIO && config.delivery !== 'daily')
      facts.push({
        label: 'Webhook',
        value: config.webhook_id ? 'Registered' : 'Not registered',
        tone: config.webhook_id ? undefined : 'warn',
      })
  }
  facts.push({ label: 'People', value: pluralize(config.row_count, 'person', 'people') })
  const said = lastErrorText(config)
  if (said)
    facts.push({
      label: 'Last error',
      value: (
        <>
          <StatusMark quiet tone="failed" /> {said}{' '}
          {nextStep(config.last_error, config.missing_scope)}
        </>
      ),
    })
  facts.push({
    label: 'Details',
    value: <AppLink href={hrSourceHref(config.name)}>Open the source</AppLink>,
  })
  return facts
}

function HrSourceCards({ sources }: { sources: readonly HrSourceConfig[] }) {
  return (
    <>
      {sources.map((config) => (
        <SectionCard
          key={config.name}
          id={`sync-${config.name}`}
          title={`${config.name} · ${isHrKind(config.kind) ? kindLabel(config.kind) : config.kind}`}
        >
          <FactList layout="properties" facts={hrFacts(config)} />
        </SectionCard>
      ))}
    </>
  )
}

export function SyncTab({
  state,
  graceDays = null,
  hrSources = [],
}: {
  state: DirectorySyncState
  graceDays?: number | null
  hrSources?: readonly HrSourceConfig[]
}) {
  const { status } = state
  if (!status)
    return (
      <div className="tw:flex tw:flex-col tw:gap-4">
        <SectionCard id="sync-off" title="Directory sync is off">
          <p className="tw:m-0 tw:text-sm">
            Nothing is read from your identity providers, and Workday and Personio are not read.
            People pushed by SCIM are still accepted. Turn on{' '}
            <AppLink href={settingHref(SYNC_SETTING)}>
              <code>{SYNC_SETTING}</code>
            </AppLink>{' '}
            to sweep Microsoft Entra ID, Okta, Google Workspace, Workday and Personio on a schedule.
          </p>
        </SectionCard>
        <HrSourceCards sources={hrSources} />
      </div>
    )
  const overview = overviewFacts(status, graceDays)
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {overview.length > 0 && (
        <SectionCard id="sync-overview" title="Sweep">
          <FactList layout="properties" facts={overview} />
        </SectionCard>
      )}
      <HrSourceCards sources={hrSources} />
      {status.providers.map((row) => (
        <SectionCard key={row.provider} id={`sync-${row.provider}`} title={row.label}>
          {row.configured ? (
            <FactList layout="properties" facts={providerFacts(row)} />
          ) : (
            <p className="tw:m-0 tw:text-sm">
              Not connected · <AppLink href={settingsHref(row.provider)}>Connect</AppLink>
            </p>
          )}
        </SectionCard>
      ))}
    </div>
  )
}
