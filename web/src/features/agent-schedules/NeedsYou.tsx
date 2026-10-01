import { Button } from '@keboola/design'
import { useState } from 'react'
import { RowActions, type RowAction } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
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

const editPromptHref = (s: ScheduleRow) =>
  `/agents?open=${encodeURIComponent(s.agent_id)}&section=schedules&schedule=${encodeURIComponent(s.id)}&focus=prompt`

function fixActions(
  schedule: ScheduleRow,
  isAdmin: boolean,
  onRetry: (schedule: ScheduleRow) => void,
  onOpenRuns: (schedule: ScheduleRow) => void,
): RowAction[] {
  const fix = schedule.attention_summary?.fix
  if (!fix) return []
  if (fix.kind === 'conversation') {
    const actions: RowAction[] = []
    if (fix.href) actions.push({ label: 'Answer in chat', href: fix.href })
    if (schedule.agent_slug) {
      actions.push({ label: 'Edit the prompt', href: editPromptHref(schedule) })
    }
    return actions
  }
  if (fix.kind === 'agent') return [{ label: 'See runs', onClick: () => onOpenRuns(schedule) }]
  if (fix.kind === 'retry') return [{ label: 'Try again', onClick: () => onRetry(schedule) }]
  if (fix.kind === 'admin') {
    return isAdmin ? [{ label: fix.label, href: '/admin/server-config#cfg-s-chat' }] : []
  }
  return fix.href ? [{ label: fix.label, href: fix.href }] : []
}

function needsAnAdmin(schedule: ScheduleRow, isAdmin: boolean): boolean {
  return schedule.attention_summary?.fix?.kind === 'admin' && !isAdmin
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
    <SectionCard
      id="act-needs"
      title={`${attention.length} schedule${attention.length === 1 ? '' : 's'} need you`}
      actions={
        <Button
          type="button"
          size="small"
          variant="outline"
          data-needs-dismiss-all
          onClick={onDismissAll}
        >
          Dismiss all
        </Button>
      }
    >
      <ul>
        {visible.map((s) => (
          <li key={s.id}>
            <Button type="button" variant="inline" data-needs-open onClick={() => onOpenRuns(s)}>
              {s.name}
            </Button>
            <span>{s.agent_name || s.agent_slug}</span>
            {!s.enabled ? <span>Paused</span> : null}
            {s.agent_is_draft ? <span>Draft agent</span> : null}
            <div>{s.attention_summary?.last_message}</div>
            <div data-needs-fix>
              {needsAnAdmin(s, isAdmin) ? <span>Needs an admin</span> : null}
              <RowActions
                actions={[
                  ...fixActions(s, isAdmin, onRetry, onOpenRuns),
                  { label: 'Dismiss', onClick: () => onDismiss(s) },
                ]}
              />
            </div>
          </li>
        ))}
      </ul>
      {overflow > 0 ? (
        <Button
          type="button"
          size="small"
          variant="inline"
          data-needs-overflow
          onClick={() => setShowAll(true)}
        >
          Show {overflow} more
        </Button>
      ) : null}
    </SectionCard>
  )
}
