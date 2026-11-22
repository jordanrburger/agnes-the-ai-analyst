import { AppLink, StateView, StatusMark, Timestamp, type Column, type Facet } from '../../patterns'
import { AgnesIcon } from '../../patterns/icons/AgnesIcon'
import { failureText, jobFailed, jobScheduleText } from './builtInJobs'
import { clip } from './present'
import type { BuiltInJob } from './types'

export const SERVICE_WORKFLOW = 'Service workflow'
export const BUILT_IN_JOBS_DOC =
  '/documentation/admin-internal-job-alerts#the-list-of-built-in-jobs'
const TURNED_OFF = 'Turned off'
const FAILURE_CHARS = 120

function jobOutcome(row: BuiltInJob): string {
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

function LastRun({ row }: { row: BuiltInJob }) {
  const at = row.last_run_at ?? row.last_result?.at ?? null
  if (!at) return <StatusMark tone="scheduled" />
  if (row.last_result?.state === 'off')
    return (
      <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-1">
        <StatusMark tone="stopped" label={TURNED_OFF} />
        <span>·</span>
        <Timestamp value={at} />
      </span>
    )
  if (!jobFailed(row)) return <Timestamp value={at} />
  return (
    <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-1">
      <StatusMark tone="failed" label="Failed" />
      <span>·</span>
      <Timestamp value={row.last_result?.at ?? at} />
      {row.problem?.url ? <AppLink href={row.problem.url}>Open the alert</AppLink> : null}
    </span>
  )
}

function LastFailure({ row }: { row: BuiltInJob }) {
  const failure = row.last_failure
  if (!failure) return <span>None</span>
  const text = failureText(failure.error)
  return (
    <span className="tw:flex tw:flex-col">
      <Timestamp value={failure.at} />
      <span title={text}>{clip(text, FAILURE_CHARS)}</span>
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
    {
      id: 'last-failure',
      header: 'Last failure',
      compact: 'hide',
      cell: (row) => <LastFailure row={row} />,
    },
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

export function serviceWorkflowsEmpty(canCreate: boolean): string {
  return canCreate
    ? 'No service workflows yet. A service workflow starts one job of a service app, on a schedule, as Agnes. Create one with New service workflow.'
    : 'No service workflows yet. A service workflow starts one job of a service app, on a schedule, as Agnes. An admin creates one once service workflows are turned on.'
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
