import {
  AppLink,
  StateView,
  StatusMark,
  Timestamp,
  formatExact,
  type Column,
  type Facet,
} from '../../patterns'
import { AgnesIcon } from '../../patterns/icons/AgnesIcon'
import { failureText, jobFailed, jobScheduleText } from './builtInJobs'
import { clip } from './present'
import type { BuiltInJob } from './types'
import { currentBrand } from '../../brand'

export const SERVICE_WORKFLOW = 'Service workflow'
export const BUILT_IN_JOBS_DOC =
  '/documentation/admin-internal-job-alerts#the-list-of-built-in-jobs'
const TURNED_OFF = 'Turned off'

export function jobOutcome(row: BuiltInJob): string {
  if (jobFailed(row)) return 'Failed'
  if (row.last_result?.state === 'off') return TURNED_OFF
  return row.last_result ? 'Succeeded' : "Hasn't run yet"
}

export function ServiceIcon({ size = 16 }: { size?: number }) {
  return (
    <span
      role="img"
      aria-label={SERVICE_WORKFLOW}
      title={SERVICE_WORKFLOW}
      className="tw:inline-flex tw:shrink-0"
    >
      <AgnesIcon name="service" size={size} />
    </span>
  )
}

function jobTitle(row: BuiltInJob): string {
  return row.kind && row.kind !== row.name ? `${row.name} · job ${row.kind}` : row.name
}

const FAILURE_CHARS = 160

function failureTip(row: BuiltInJob): string | undefined {
  const failure = row.last_failure
  if (!failure) return undefined
  const first = failureText(failure.error).split('\n')[0] ?? ''
  return `Last failure ${formatExact(failure.at)}: ${clip(first, FAILURE_CHARS)}`
}

function LastRun({ row }: { row: BuiltInJob }) {
  const at = row.last_run_at ?? row.last_result?.at ?? null
  if (!at) return <StatusMark tone="scheduled" />
  const tip = failureTip(row)
  if (row.last_result?.state === 'off')
    return (
      <span title={tip} className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-1">
        <StatusMark tone="stopped" label={TURNED_OFF} />
        <span>·</span>
        <Timestamp value={at} />
      </span>
    )
  if (!jobFailed(row))
    return (
      <span title={tip}>
        <Timestamp value={at} />
      </span>
    )
  return (
    <span title={tip} className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-1">
      <StatusMark tone="failed" label="Failed" />
      <span>·</span>
      <Timestamp value={at} />
      {row.problem?.url ? <AppLink href={row.problem.url}>Open the alert</AppLink> : null}
    </span>
  )
}

export function builtInJobColumns(): Column<BuiltInJob>[] {
  return [
    {
      id: 'job',
      header: 'Job',
      cell: (row) => <span title={jobTitle(row)}>{row.label}</span>,
    },
    { id: 'schedule', header: 'Schedule', cell: (row) => jobScheduleText(row.schedule) },
    { id: 'last-run', header: 'Last run', cell: (row) => <LastRun row={row} /> },
  ]
}

export const JOB_FACETS: Facet<BuiltInJob>[] = [
  { key: 'area', label: 'Area', values: (row) => [row.area] },
  {
    key: 'result',
    label: 'Last run',
    values: (row) => [jobOutcome(row)],
    order: ['Failed', 'Succeeded', TURNED_OFF, "Hasn't run yet"],
  },
]

export function serviceWorkflowsEmpty(canCreate: boolean, action = 'New service workflow'): string {
  const brand = currentBrand().full
  return canCreate
    ? `No service workflows yet. A service workflow starts one job of a service app, on a schedule, as ${brand}. Create one with ${action}.`
    : `No service workflows yet. A service workflow starts one job of a service app, on a schedule, as ${brand}. An admin creates one once service workflows are turned on.`
}

export function BuiltInJobsEmpty({ reported }: { reported: boolean }) {
  return (
    <StateView
      state="empty"
      message={
        reported ? (
          'The scheduler reports no jobs.'
        ) : (
          <>
            The scheduler has not reported its jobs yet. It reports within a minute of starting. If
            this stays empty, read{' '}
            <AppLink href={BUILT_IN_JOBS_DOC}>how the list is filled</AppLink>.
          </>
        )
      }
    />
  )
}
