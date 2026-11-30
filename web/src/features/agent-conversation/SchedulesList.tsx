import { ButtonInline } from '@keboola/design'
import type { ReactNode } from 'react'
import {
  AppLink,
  ListRow,
  OverflowMenu,
  type OverflowMenuItem,
  relativeAgo,
  StatusMark,
  STATUS_WORDS,
  type StatusTone,
} from '../../patterns'
import { cadenceWords } from '../agent-schedules/cadence'
import { isStuck } from '../agent-schedules/attention'
import type { ScheduleRow } from '../agent-schedules/types'
import { fixesConnection, plainError } from '../agents-list/errors'
import { isFailed } from '../agents-list/RunDrawer'
import { elapsed, nextRunWords } from '../agents-list/when'

export function scheduleFix(schedule: ScheduleRow): { label: string; href: string } | null {
  const last = schedule.last_run
  if (!last || last.acknowledged_at || !isFailed(last.status)) return null
  const issue = fixesConnection(plainError(last.error_message, last.error_code))
    ? schedule.connection_issues[0]
    : undefined
  if (issue)
    return {
      label: `${issue.kind === 'expired' ? 'Reconnect' : 'Connect'} ${issue.name}`,
      href: issue.href,
    }
  return sectionFix(last.fix)
}

export function sectionFix(
  fix: { kind: string; label: string; href?: string | null } | null | undefined,
): { label: string; href: string } | null {
  return fix?.kind === 'section' && fix.href ? { label: fix.label, href: fix.href } : null
}

export interface ScheduleHandlers {
  canRun: (schedule: ScheduleRow) => boolean
  runPending: (schedule: ScheduleRow) => boolean
  onRun: (schedule: ScheduleRow) => void
  onStop?: (runId: string) => void
  stopOff?: string
  onAnswer?: (runId: string) => void
  onDetails?: (runId: string) => void
  failures?: (schedule: ScheduleRow) => number
  menuFor?: (schedule: ScheduleRow) => OverflowMenuItem[]
}

function inlineAction(label: string, onClick: () => void) {
  return (
    <ButtonInline variant="link-reverse" onClick={onClick}>
      {label}
    </ButtonInline>
  )
}

function problem(
  schedule: ScheduleRow,
  h: ScheduleHandlers,
): { tone: StatusTone; text: string; action?: ReactNode } | null {
  const last = schedule.last_run
  if (last?.started_at && isStuck(schedule))
    return {
      tone: 'stuck',
      text: `${STATUS_WORDS.stuck} · ${elapsed(last.started_at)}`,
      action: h.onStop ? (
        inlineAction('Stop', () => h.onStop?.(last.id))
      ) : h.stopOff ? (
        <span className="sched-list__quiet">{h.stopOff}</span>
      ) : undefined,
    }
  if (!last || last.acknowledged_at) return null
  if (isFailed(last.status)) {
    const times = h.failures?.(schedule) ?? 1
    const fix = scheduleFix(schedule)
    return {
      tone: 'failed',
      text:
        times > 1
          ? `${STATUS_WORDS.failed} ${times} times`
          : last.started_at
            ? `${STATUS_WORDS.failed} ${relativeAgo(last.started_at)}`
            : STATUS_WORDS.failed,
      action: fix ? (
        <ButtonInline variant="link-reverse" asChild>
          <AppLink href={fix.href}>{fix.label}</AppLink>
        </ButtonInline>
      ) : h.onDetails ? (
        inlineAction('See why', () => h.onDetails?.(last.id))
      ) : undefined,
    }
  }
  if (last.status === 'needs_input')
    return {
      tone: 'needs-you',
      text: STATUS_WORDS['needs-you'],
      action: h.onAnswer ? inlineAction('Answer', () => h.onAnswer?.(last.id)) : undefined,
    }
  if (last.status === 'needs_attention') {
    const fix = sectionFix(last.fix) ?? sectionFix(schedule.attention_summary?.fix)
    return {
      tone: 'needs-you',
      text: STATUS_WORDS['needs-you'],
      action: fix ? (
        <ButtonInline variant="link-reverse" asChild>
          <AppLink href={fix.href}>{fix.label}</AppLink>
        </ButtonInline>
      ) : h.onDetails ? (
        inlineAction('See why', () => h.onDetails?.(last.id))
      ) : undefined,
    }
  }
  return null
}

export function schedulePhrase(schedule: ScheduleRow): string {
  if (!schedule.enabled) return 'Paused'
  const cadence = cadenceWords(
    schedule.schedule_label,
    schedule.schedule,
    schedule.next_run_at,
    schedule.timezone,
  )
  const next = schedule.next_run_at
    ? nextRunWords(schedule.next_run_at).replace(/^Next run /, 'next ')
    : ''
  return [cadence, next].filter(Boolean).join(' · ')
}

export function SchedulesList({
  schedules,
  ...handlers
}: { schedules: ScheduleRow[] } & ScheduleHandlers) {
  const { canRun, runPending, onRun, menuFor } = handlers
  return (
    <ul className="sched-list" aria-label="Schedules">
      {schedules.map((s) => {
        const flag = problem(s, handlers)
        const menu: OverflowMenuItem[] = [
          ...(canRun(s)
            ? [{ label: 'Run now', disabled: runPending(s), onSelect: () => onRun(s) }]
            : []),
          ...(menuFor ? menuFor(s) : []),
        ]
        return (
          <li key={s.id}>
            <ListRow
              strong
              interactive={false}
              title={s.name}
              sub={schedulePhrase(s)}
              noteMark={flag ? <StatusMark tone={flag.tone} bare /> : undefined}
              note={
                flag ? (
                  <>
                    {flag.text}
                    {flag.action ? (
                      <>
                        <span aria-hidden className="sched-list__sep">
                          ·
                        </span>
                        {flag.action}
                      </>
                    ) : null}
                  </>
                ) : undefined
              }
              noteTone={flag?.tone === 'failed' ? 'danger' : flag ? 'warning' : undefined}
              action={
                menu.length > 0 ? (
                  <OverflowMenu variant="invisible" label="Schedule actions" items={menu} />
                ) : undefined
              }
            />
          </li>
        )
      })}
    </ul>
  )
}
