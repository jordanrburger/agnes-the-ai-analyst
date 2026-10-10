import { Button, ButtonInline } from '@keboola/design'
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

function editPromptHref(s: ScheduleRow): string {
  return `/agents?open=${encodeURIComponent(s.agent_id)}&section=schedules&schedule=${encodeURIComponent(s.id)}&focus=prompt`
}

function fixActions(
  schedule: ScheduleRow,
  isAdmin: boolean,
  onRetry: (schedule: ScheduleRow) => void,
  onOpenRuns: (schedule: ScheduleRow) => void,
): RowAction[] {
  const summary = schedule.attention_summary
  const fix = summary?.fix
  if (summary?.last_status === 'needs_input') {
    const answer: RowAction[] =
      fix?.kind === 'conversation' && fix.href ? [{ label: 'Answer in chat', href: fix.href }] : []
    return [...answer, { label: 'Edit the prompt', href: editPromptHref(schedule) }]
  }
  if (!fix) return []
  const short = fix.label.split(' — ')[0] ?? fix.label
  if (fix.kind === 'agent') return [{ label: 'See runs', onClick: () => onOpenRuns(schedule) }]
  if (fix.kind === 'retry') {
    if (!schedule.agent_slug) return []
    const once = !schedule.enabled || schedule.agent_is_draft
    return [
      {
        label: once ? `${short} once` : short,
        title: fix.label,
        onClick: () => onRetry(schedule),
      },
    ]
  }
  if (fix.href) return [{ label: short, href: fix.href, title: fix.label }]
  if (isAdmin) {
    return [
      {
        label: /daily AI budget/.test(fix.label)
          ? 'Raise the daily budget'
          : 'Open server settings',
        href: '/admin/server-config#cfg-s-chat',
        title: fix.label,
      },
    ]
  }
  return []
}

function needsAnAdmin(schedule: ScheduleRow, isAdmin: boolean): boolean {
  const summary = schedule.attention_summary
  const fix = summary?.fix
  return (
    !isAdmin &&
    summary?.last_status !== 'needs_input' &&
    fix != null &&
    fix.kind !== 'agent' &&
    fix.kind !== 'retry' &&
    !fix.href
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
    <SectionCard
      id="act-needs"
      title={`${attention.length} ${attention.length === 1 ? 'schedule needs' : 'schedules need'} you`}
      meta="These ran while nobody was watching. Fix the cause and try again, or dismiss what you’ve already handled."
      actions={
        <Button size="small" variant="secondary" data-needs-dismiss-all onClick={onDismissAll}>
          Dismiss all
        </Button>
      }
    >
      <ul className="tw:list-none tw:m-0 tw:p-0">
        {visible.map((s, index) => {
          const a = s.attention_summary
          return (
            <li
              key={s.id}
              className={`tw:flex tw:items-center tw:gap-4 tw:py-3${index > 0 ? ' tw:border-t tw:border-border' : ''}`}
            >
              <div className="tw:flex-1 tw:min-w-0">
                <div className="tw:flex tw:flex-wrap tw:items-baseline tw:gap-x-2">
                  <ButtonInline
                    className="tw:font-medium"
                    data-needs-open
                    title="Show this schedule’s runs"
                    onClick={() => onOpenRuns(s)}
                  >
                    {s.name}
                  </ButtonInline>{' '}
                  <span className="tw:text-sm tw:text-muted-foreground">
                    {s.agent_name || s.agent_slug}
                  </span>
                  {!s.enabled ? (
                    <span> · Paused</span>
                  ) : s.agent_is_draft ? (
                    <span> · Draft agent</span>
                  ) : null}
                </div>
                {a ? (
                  <div className="tw:text-sm tw:text-muted-foreground tw:truncate">
                    {whatHappened(a)}
                    {a.last_message ? (
                      <>
                        {' · '}
                        <span title={a.last_message}>{a.last_message}</span>
                      </>
                    ) : null}
                  </div>
                ) : null}
              </div>
              <div data-needs-fix className="tw:flex tw:items-center tw:gap-2 tw:shrink-0">
                {needsAnAdmin(s, isAdmin) ? (
                  <span
                    className="tw:text-sm tw:text-muted-foreground"
                    title={s.attention_summary?.fix?.label}
                  >
                    Needs an admin
                  </span>
                ) : null}
                <RowActions
                  actions={[
                    ...fixActions(s, isAdmin, onRetry, onOpenRuns),
                    { label: 'Dismiss', onClick: () => onDismiss(s) },
                  ]}
                />
              </div>
            </li>
          )
        })}
      </ul>
      {overflow > 0 ? (
        <Button size="small" variant="inline" data-needs-overflow onClick={() => setShowAll(true)}>
          Show {overflow} more
        </Button>
      ) : null}
    </SectionCard>
  )
}
