import { AppLink, FactList, StatusMark, Timestamp, type Fact } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { settingsHref, type DirectorySyncProvider, type DirectorySyncStatus } from './syncModel'

function when(value: string | null) {
  return value ? <Timestamp value={value} /> : 'Never'
}

function providerFacts(row: DirectorySyncProvider): Fact[] {
  const facts: Fact[] = [
    { label: 'Last read', value: when(row.last_run_at) },
    { label: 'Last success', value: when(row.last_success_at) },
    {
      label: 'People',
      value: `${pluralize(row.counts.people, 'person', 'people')}${
        row.counts.stale > 0 ? `, ${formatNumber(row.counts.stale)} not reported lately` : ''
      }`,
    },
  ]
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
          <StatusMark quiet tone="failed" /> {row.hint ?? row.last_error}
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

export function SyncTab({ status }: { status: DirectorySyncStatus }) {
  const overview: Fact[] = []
  if (status.schedule) overview.push({ label: 'Schedule', value: status.schedule })
  if (status.last_sweep_at)
    overview.push({ label: 'Last sweep', value: when(status.last_sweep_at) })
  if (status.departure_grace_days !== null && status.departure_grace_days !== undefined)
    overview.push({
      label: 'Departure grace',
      value: pluralize(status.departure_grace_days, 'day'),
    })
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
