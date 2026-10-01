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

const ITEM_KIND: Record<string, string> = {
  needs_input: 'question',
  needs_attention: 'flagged',
}

const VERB: Record<string, string> = {
  failed: 'Failed',
  needs_input: 'Asked you something',
  needs_attention: 'A tool call was refused',
}

function formatTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

function whatHappened(a: NonNullable<ScheduleRow['attention_summary']>): string {
  if (a.count === 1) {
    const verb = VERB[a.last_status ?? ''] ?? 'Needs you'
    return a.last_at ? `${verb} ${formatTime(a.last_at)}` : verb
  }
  const since = a.first_at ? ` since ${formatTime(a.first_at)}` : ''
  return a.all_failed ? `Failed ${a.count} times${since}` : `${a.count} runs need you${since}`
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
  const summary = schedule.attention_summary
  const fix = summary?.fix
  if (!fix && summary?.last_status !== 'needs_input') return null
  const short = fix?.label.split(' — ')[0] ?? ''
  if (summary?.last_status === 'needs_input') {
    return (
      <>
        {fix?.kind === 'conversation' && fix.href ? (
          <a className="act-fix" href={fix.href}>
            Answer in chat
          </a>
        ) : null}
        <a
          className="act-fix"
          href={`/agents?open=${encodeURIComponent(schedule.agent_id)}&section=schedules&schedule=${encodeURIComponent(schedule.id)}&focus=prompt`}
        >
          Edit the prompt
        </a>
      </>
    )
  }
  if (!fix) return null
  if (fix.kind === 'agent') {
    return (
      <button type="button" className="act-fix" onClick={() => onOpenRuns(schedule)}>
        See runs
      </button>
    )
  }
  if (fix.kind === 'retry') {
    if (!schedule.agent_slug) return null
    const once = !schedule.enabled || schedule.agent_is_draft
    return (
      <button
        type="button"
        className="act-fix act-fix--retry"
        title={fix.label}
        onClick={() => onRetry(schedule)}
      >
        {once ? `${short} once` : short}
      </button>
    )
  }
  if (fix.href) {
    return (
      <a className="act-fix" href={fix.href} title={fix.label}>
        {short}
      </a>
    )
  }
  if (isAdmin) {
    return (
      <a className="act-fix" href="/admin/server-config#cfg-s-chat" title={fix.label}>
        {/daily AI budget/.test(fix.label) ? 'Raise the daily budget' : 'Open server settings'}
      </a>
    )
  }
  return (
    <span className="act-fix act-fix--note" title={fix.label}>
      Needs an admin
    </span>
  )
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
    <section
      className="act-needs act-needs--plain"
      id="act-needs"
      aria-labelledby="act-needs-title"
    >
      <div className="act-needs__head">
        <div className="act-needs__intro">
          <h2 className="act-needs__title" id="act-needs-title">
            {attention.length} {attention.length === 1 ? 'schedule needs' : 'schedules need'} you
          </h2>
          <p className="act-needs__hint">
            These ran while nobody was watching. Fix the cause and try again, or dismiss what you’ve
            already handled.
          </p>
        </div>
        <button
          type="button"
          className="act-needs__all"
          data-needs-dismiss-all
          onClick={onDismissAll}
        >
          Dismiss all
        </button>
      </div>
      <ul className="act-needs__list">
        {visible.map((s) => {
          const a = s.attention_summary
          const kind = ITEM_KIND[a?.last_status ?? ''] ?? 'failed'
          return (
            <li key={s.id} className={`act-needs__item act-needs__item--${kind}`}>
              <div className="act-needs__body">
                <p className="act-needs__line">
                  <button
                    type="button"
                    className="act-needs__name"
                    data-needs-open
                    title="Show this schedule’s runs"
                    onClick={() => onOpenRuns(s)}
                  >
                    {s.name}
                  </button>
                  <span className="act-needs__agent">{s.agent_name || s.agent_slug}</span>
                  {!s.enabled ? (
                    <span className="act-needs__tag">Paused</span>
                  ) : s.agent_is_draft ? (
                    <span className="act-needs__tag">Draft agent</span>
                  ) : null}
                </p>
                {a ? (
                  <p className="act-needs__what">
                    {whatHappened(a)}
                    {a.last_message ? (
                      <span className="act-needs__msg" title={a.last_message}>
                        {a.last_message}
                      </span>
                    ) : null}
                  </p>
                ) : null}
              </div>
              <span className="act-needs__acts">
                <span className="act-needs__fix" data-needs-fix>
                  <FixAction
                    schedule={s}
                    isAdmin={isAdmin}
                    onRetry={onRetry}
                    onOpenRuns={onOpenRuns}
                  />
                </span>
                <button
                  type="button"
                  className="act-needs__dismiss"
                  data-needs-dismiss={s.id}
                  onClick={() => onDismiss(s)}
                >
                  Dismiss
                </button>
              </span>
            </li>
          )
        })}
      </ul>
      {overflow > 0 ? (
        <button
          type="button"
          className="act-needs__more"
          data-needs-overflow
          onClick={() => setShowAll(true)}
        >
          Show {overflow} more
        </button>
      ) : null}
    </section>
  )
}
