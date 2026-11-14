import { AppLink, FactList, StatusMark, Timestamp, type Fact } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { settingHref } from './DirectorySettings'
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
    overview.push({ label: 'Departure grace', value: pluralize(graceDays, 'day') })
  return overview
}

export function SyncTab({
  state,
  graceDays = null,
}: {
  state: DirectorySyncState
  graceDays?: number | null
}) {
  const { status } = state
  if (!status)
    return (
      <SectionCard id="sync-off" title="Directory sync is off">
        <p className="tw:m-0 tw:text-sm">
          Nothing is read from your identity providers. Turn on{' '}
          <AppLink href={settingHref(SYNC_SETTING)}>
            <code>{SYNC_SETTING}</code>
          </AppLink>{' '}
          to sweep Microsoft Entra ID, Okta or Google Workspace on a schedule.
        </p>
      </SectionCard>
    )
  const overview = overviewFacts(status, graceDays)
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {overview.length > 0 && (
        <SectionCard id="sync-overview" title="Sweep">
          <FactList layout="properties" facts={overview} />
        </SectionCard>
      )}
      {status.providers.map((row) => (
        <SectionCard
          key={row.provider}
          id={`sync-${row.provider}`}
          title={row.label}
          description={
            row.configured ? undefined : (
              <>
                Not connected · <AppLink href={settingsHref(row.provider)}>Connect</AppLink>
              </>
            )
          }
        >
          {row.configured && <FactList layout="properties" facts={providerFacts(row)} />}
        </SectionCard>
      ))}
    </div>
  )
}
