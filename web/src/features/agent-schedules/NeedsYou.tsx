import { useState } from 'react'
import type { ScheduleRow } from './types'

const VISIBLE_LIMIT = 5

export interface NeedsYouProps {
  schedules: ScheduleRow[]
  isAdmin: boolean
  onDismiss: (schedule: ScheduleRow) => void
  onDismissAll: () => void
  onRetry: (schedule: ScheduleRow) => void
  onOpenRuns: (schedule: ScheduleRow) => void
}

function needsAttention(s: ScheduleRow): boolean {
  return s.attention_count > 0 && s.attention_summary != null
}

function sortByRecency(rows: ScheduleRow[]): ScheduleRow[] {
  return [...rows].sort((a, b) => {
    const at = a.attention_summary?.last_at
    const bt = b.attention_summary?.last_at
    if (!at && !bt) return 0
    if (!at) return 1
    if (!bt) return -1
    return bt.localeCompare(at)
  })
}

function FixAction({
  schedule,
  isAdmin,
  onRetry,
  onOpenRuns,
}: {
  schedule: ScheduleRow
  isAdmin: boolean
  onRetry: (schedule: ScheduleRow) => void
  onOpenRuns: (schedule: ScheduleRow) => void
}) {
  const fix = schedule.attention_summary?.fix
  if (!fix) return null
  if (fix.kind === 'conversation') {
    return (
      <>
        {fix.href ? (
          <a className="icon-btn" href={fix.href}>
            Answer in chat
          </a>
        ) : null}
        {schedule.agent_slug ? (
          <a
            className="icon-btn"
            href={`/agents?open=${encodeURIComponent(schedule.agent_id)}&section=schedules&schedule=${encodeURIComponent(schedule.id)}&focus=prompt`}
          >
            Edit the prompt
          </a>
        ) : null}
      </>
    )
  }
  if (fix.kind === 'agent') {
    return (
      <button className="icon-btn" onClick={() => onOpenRuns(schedule)}>
        See runs
      </button>
    )
  }
  if (fix.kind === 'retry') {
    return (
      <button className="icon-btn" onClick={() => onRetry(schedule)}>
        Try again
      </button>
    )
  }
  if (fix.kind === 'admin') {
    if (isAdmin) {
      return (
        <a className="icon-btn" href="/admin/server-config#cfg-s-chat">
          {fix.label}
        </a>
      )
    }
    return <span className="muted">Needs an admin</span>
  }
  return fix.href ? (
    <a className="icon-btn" href={fix.href}>
      {fix.label}
    </a>
  ) : null
}

export function NeedsYou({
  schedules,
  isAdmin,
  onDismiss,
  onDismissAll,
  onRetry,
  onOpenRuns,
}: NeedsYouProps) {
  const [showAll, setShowAll] = useState(false)
  const attention = sortByRecency(schedules.filter(needsAttention))
  if (attention.length === 0) return null
  const visible = showAll ? attention : attention.slice(0, VISIBLE_LIMIT)
  const overflow = attention.length - visible.length

  return (
    <div className="act-needs" id="act-needs">
      <div className="act-needs__head">
        <span>
          {attention.length} schedule{attention.length === 1 ? '' : 's'} need you
        </span>
        <button type="button" data-needs-dismiss-all onClick={onDismissAll}>
          Dismiss all
        </button>
      </div>
      <ul className="act-needs__list">
        {visible.map((s) => (
          <li key={s.id}>
            <button type="button" data-needs-open onClick={() => onOpenRuns(s)}>
              {s.name}
            </button>
            <span className="act-needs__agent">{s.agent_name || s.agent_slug}</span>
            {!s.enabled ? <span className="act-needs__tag">Paused</span> : null}
            {s.agent_is_draft ? <span className="act-needs__tag">Draft agent</span> : null}
            <div className="act-needs__what">{s.attention_summary?.last_message}</div>
            <div className="act-needs__fix" data-needs-fix>
              <FixAction schedule={s} isAdmin={isAdmin} onRetry={onRetry} onOpenRuns={onOpenRuns} />
              <button type="button" data-needs-dismiss={s.id} onClick={() => onDismiss(s)}>
                Dismiss
              </button>
            </div>
          </li>
        ))}
      </ul>
      {overflow > 0 ? (
        <button type="button" data-needs-overflow onClick={() => setShowAll(true)}>
          Show {overflow} more
        </button>
      ) : null}
    </div>
  )
}
