import { RowActions, type Column, type RowAction } from '../../patterns'
import { StatusBadge, runStatusTone } from './StatusBadge'
import type { ScheduleRow } from './types'

export function searchText(s: ScheduleRow): string[] {
  return [s.name ?? '', s.agent_name ?? '', s.prompt ?? '']
}

const NO_AGENT_TITLE = 'This agent no longer has a slug — actions are unavailable'

function formatTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  })
}

function ConnectionNote({ issues }: { issues: ScheduleRow['connection_issues'] }) {
  const [first] = issues
  if (!first) return null
  if (issues.length === 1) {
    const expired = first.kind === 'expired'
    return (
      <span className="tw:block tw:text-xs tw:text-warning">
        <span>
          {expired ? `Connection to ${first.name} expired` : `${first.name} not connected`}
        </span>
        {expired ? null : (
          <>
            {' · '}
            <a className="tw:text-primary" href={first.href}>
              Connect
            </a>
          </>
        )}
      </span>
    )
  }
  const allExpired = issues.every((c) => c.kind === 'expired')
  return (
    <span
      className="tw:block tw:text-xs tw:text-warning"
      title={issues.map((c) => c.name).join(', ')}
    >
      <span>
        {issues.length} connections {allExpired ? 'expired' : 'unavailable'}
      </span>
      {allExpired ? null : (
        <>
          {' · '}
          <a className="tw:text-primary" href="/me/connections">
            Connect
          </a>
        </>
      )}
    </span>
  )
}

const DUE_GRACE_MS = 5 * 60_000

function nextRunWords(iso: string, running: boolean): string {
  const overdue = Date.now() - Date.parse(iso)
  if (overdue >= 0 && running) return 'After this run'
  if (overdue > DUE_GRACE_MS) return `Late · ${formatTime(iso)}`
  if (overdue >= 0) return 'Due now'
  return formatTime(iso)
}

function NextRun({ s }: { s: ScheduleRow }) {
  if (s.next_run_at) {
    return (
      <>
        <time dateTime={s.next_run_at}>
          {nextRunWords(
            s.next_run_at,
            s.last_run?.status === 'running' || s.last_run?.status === 'queued',
          )}
        </time>
        <ConnectionNote issues={s.connection_issues} />
      </>
    )
  }
  if (!s.enabled) return <span className="tw:text-muted-foreground">Paused</span>
  if (s.agent_is_draft) return <span className="tw:text-muted-foreground">Agent is a draft</span>
  return <span className="tw:text-muted-foreground">—</span>
}

const DISPATCH_LABEL: Record<string, string> = {
  enqueued: 'Queued',
  backlogged: 'Still queued',
  failed_enqueue: 'Could not queue',
}

function LastRun({ s }: { s: ScheduleRow }) {
  if (s.last_run) {
    return (
      <span className="tw:inline-flex tw:items-center tw:gap-2">
        <StatusBadge tone={runStatusTone(s.last_run.status)}>{s.last_run.status}</StatusBadge>
        {s.last_run.started_at ? (
          <time dateTime={s.last_run.started_at}>{formatTime(s.last_run.started_at)}</time>
        ) : null}
      </span>
    )
  }
  if (s.last_dispatch_status) {
    return (
      <StatusBadge tone={s.last_dispatch_status === 'failed_enqueue' ? 'danger' : 'muted'}>
        {DISPATCH_LABEL[s.last_dispatch_status] ?? s.last_dispatch_status}
      </StatusBadge>
    )
  }
  return <span className="tw:text-muted-foreground">Hasn't run yet</span>
}

export const SCHEDULE_COLUMNS: Column<ScheduleRow>[] = [
  {
    id: 'schedule',
    header: 'Schedule',
    cell: (s) => (
      <>
        <div className="tw:font-medium">{s.name}</div>
        {s.agent_slug ? (
          <a
            className="tw:text-sm tw:text-muted-foreground tw:no-underline"
            href={`/agents?open=${encodeURIComponent(s.agent_id)}&section=schedules`}
          >
            {s.agent_name || s.agent_slug}
          </a>
        ) : (
          <span className="tw:text-muted-foreground">{s.agent_name || s.agent_id}</span>
        )}
      </>
    ),
  },
  {
    id: 'cadence',
    header: 'Cadence',
    cell: (s) =>
      s.schedule_label ? (
        <span title={s.schedule}>{s.schedule_label}</span>
      ) : (
        <code>{s.schedule}</code>
      ),
  },
  {
    id: 'next_run',
    header: 'Next run',
    cell: (s) => <NextRun s={s} />,
  },
  {
    id: 'last_run',
    header: 'Last run',
    cell: (s) => <LastRun s={s} />,
  },
]

export function scheduleRowActions(
  s: ScheduleRow,
  onRunNow: (s: ScheduleRow) => void,
  onTogglePause: (s: ScheduleRow) => void,
  onDelete: (s: ScheduleRow) => void,
  writing: readonly string[],
  runsAvailable: boolean,
) {
  const disabled = !s.agent_slug
  const title = disabled ? NO_AGENT_TITLE : undefined
  const actions: RowAction[] = []
  if (runsAvailable) {
    actions.push({
      label: 'Run now',
      title,
      disabled: disabled || writing.includes('run:' + s.id),
      onClick: () => onRunNow(s),
    })
  }
  actions.push(
    {
      label: s.enabled ? 'Pause' : 'Resume',
      title,
      disabled: disabled || writing.includes('pause:' + s.id),
      onClick: () => onTogglePause(s),
    },
    {
      label: 'Edit',
      tone: 'primary',
      title,
      disabled,
      href: `/agents?open=${encodeURIComponent(s.agent_id)}&section=schedules&schedule=${encodeURIComponent(s.id)}`,
    },
    {
      label: 'Delete',
      tone: 'danger',
      title,
      disabled: disabled || writing.includes('delete:' + s.id),
      onClick: () => onDelete(s),
    },
  )
  return <RowActions actions={actions} />
}
