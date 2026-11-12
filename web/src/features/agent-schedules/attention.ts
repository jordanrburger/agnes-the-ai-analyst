import type { RowAction } from '../../patterns'
import { STATUS_WORDS, type StatusTone } from '../../patterns/statusWords'
import runTiming from './runTiming.json'
import type { ScheduleRow } from './types'

export const STUCK_AFTER_MS = runTiming.stuck_after_minutes * 60_000

export function isStuck(s: ScheduleRow, now: Date = new Date()): boolean {
  const last = s.last_run
  if (!last?.started_at || (last.status !== 'running' && last.status !== 'queued')) return false
  const started = Date.parse(last.started_at)
  return !Number.isNaN(started) && now.getTime() - started > STUCK_AFTER_MS
}

export function needsAttention(s: ScheduleRow): boolean {
  return s.attention_count > 0 && s.attention_summary != null
}

export const scheduleAsks = (s: ScheduleRow) =>
  needsAttention(s) &&
  !s.attention_summary!.all_failed &&
  s.attention_summary!.last_status !== 'failed'

export const scheduleFails = (s: ScheduleRow) =>
  (needsAttention(s) && !scheduleAsks(s)) ||
  ((s.last_run?.status === 'failed' || s.last_run?.status === 'error') &&
    !s.last_run.acknowledged_at)

function editPromptHref(s: ScheduleRow): string {
  return `/agents?open=${encodeURIComponent(s.agent_id)}&section=schedules&schedule=${encodeURIComponent(s.id)}&focus=prompt`
}

export function fixActions(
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

export function needsAnAdmin(schedule: ScheduleRow, isAdmin: boolean): boolean {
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

export function scheduleHealth(
  s: ScheduleRow,
  now: Date = new Date(),
): {
  tone: StatusTone
  label: string
  at: string | null
} {
  const last = s.last_run
  const at = last?.started_at ?? null
  const status = last?.status ?? ''
  const live = (tone: StatusTone) => (s.enabled ? tone : 'paused')
  const words = (tone: StatusTone, when: string | null = at) => ({
    tone: live(tone),
    label: STATUS_WORDS[tone],
    at: when,
  })
  if (status === 'running' || status === 'queued')
    return words(isStuck(s, now) ? 'stuck' : 'running', null)
  if (needsAttention(s)) return words('needs-you')
  if (status === 'failed' || status === 'error') return words('failed')
  if (status === 'needs_input' || status === 'needs_attention') return words('needs-you')
  if (status === 'cancelled') return words('stopped')
  if (status) return words('ready')
  return words('scheduled', null)
}
