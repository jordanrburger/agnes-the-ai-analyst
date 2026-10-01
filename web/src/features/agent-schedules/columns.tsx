import type { Column } from '../../patterns'
import type { ScheduleRow } from './types'

export function matchesFilter(s: ScheduleRow, filter: string): boolean {
  const q = filter.trim().toLowerCase()
  if (!q) return true
  return (
    (s.name ?? '').toLowerCase().includes(q) ||
    (s.agent_name ?? '').toLowerCase().includes(q) ||
    (s.prompt ?? '').toLowerCase().includes(q)
  )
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
      <span className="act-conn-note">
        <span className="act-conn-note__txt">
          {expired ? `Connection to ${first.name} expired` : `${first.name} not connected`}
        </span>
        {expired ? null : (
          <>
            {' · '}
            <a className="act-conn-note__fix" href={first.href}>
              Connect
            </a>
          </>
        )}
      </span>
    )
  }
  const allExpired = issues.every((c) => c.kind === 'expired')
  return (
    <span className="act-conn-note" title={issues.map((c) => c.name).join(', ')}>
      <span className="act-conn-note__txt">
        {issues.length} connections {allExpired ? 'expired' : 'unavailable'}
      </span>
      {allExpired ? null : (
        <>
          {' · '}
          <a className="act-conn-note__fix" href="/me/connections">
            Connect
          </a>
        </>
      )}
    </span>
  )
}

function NextRun({ s }: { s: ScheduleRow }) {
  if (s.next_run_at) {
    return (
      <>
        <time dateTime={s.next_run_at}>{formatTime(s.next_run_at)}</time>
        <ConnectionNote issues={s.connection_issues} />
      </>
    )
  }
  if (!s.enabled) return <span className="muted">Paused</span>
  if (s.agent_is_draft) return <span className="muted">Agent is a draft</span>
  return <span className="muted">—</span>
}

const LAST_RUN_TONE: Record<string, string> = {
  succeeded: 'success',
  failed: 'danger',
  running: 'info',
  queued: 'info',
  needs_input: 'warn',
  needs_attention: 'warn',
  cancelled: 'muted',
  expired: 'warn',
}

const DISPATCH_LABEL: Record<string, string> = {
  enqueued: 'Queued',
  backlogged: 'Still queued',
  failed_enqueue: 'Could not queue',
}

function LastRun({ s }: { s: ScheduleRow }) {
  if (s.last_run) {
    const tone = LAST_RUN_TONE[s.last_run.status] ?? 'muted'
    return (
      <>
        <span className={'status-pill status-' + tone}>{s.last_run.status}</span>
        {s.last_run.started_at ? (
          <time dateTime={s.last_run.started_at}>{formatTime(s.last_run.started_at)}</time>
        ) : null}
      </>
    )
  }
  if (s.last_dispatch_status) {
    const tone = s.last_dispatch_status === 'failed_enqueue' ? 'danger' : 'muted'
    return (
      <span className={'status-pill status-' + tone}>
        {DISPATCH_LABEL[s.last_dispatch_status] ?? s.last_dispatch_status}
      </span>
    )
  }
  return <span className="muted">Hasn't run yet</span>
}

export const SCHEDULE_COLUMNS: Column<ScheduleRow>[] = [
  {
    id: 'schedule',
    header: 'Schedule',
    cell: (s) => (
      <>
        <div className="act-name">{s.name}</div>
        {s.agent_slug ? (
          <a
            className="act-agent"
            href={`/agents?open=${encodeURIComponent(s.agent_id)}&section=schedules`}
          >
            {s.agent_name || s.agent_slug}
          </a>
        ) : (
          <span className="muted">{s.agent_name || s.agent_id}</span>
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
  return (
    <div className="row-actions" data-row-actions>
      {runsAvailable ? (
        <button
          className="icon-btn"
          title={title}
          disabled={disabled || writing.includes('run:' + s.id)}
          onClick={() => onRunNow(s)}
        >
          Run now
        </button>
      ) : null}
      <button
        className="icon-btn"
        title={title}
        disabled={disabled || writing.includes('pause:' + s.id)}
        onClick={() => onTogglePause(s)}
      >
        {s.enabled ? 'Pause' : 'Resume'}
      </button>
      {s.agent_slug ? (
        <a
          className="icon-btn primary"
          href={`/agents?open=${encodeURIComponent(s.agent_id)}&section=schedules&schedule=${encodeURIComponent(s.id)}`}
        >
          Edit
        </a>
      ) : (
        <span className="icon-btn primary" aria-disabled="true" title={title}>
          Edit
        </span>
      )}
      <button
        className="icon-btn danger"
        title={title}
        disabled={disabled || writing.includes('delete:' + s.id)}
        onClick={() => onDelete(s)}
      >
        Delete
      </button>
    </div>
  )
}
