import { keepAcronyms } from '../../patterns'
import type { BriefItem } from '../../patterns/BriefCard'
import type { ScheduleRow } from '../agent-schedules/types'
import type { HomePin, InboxItem } from './api'
import { biggestMove } from './dayLine'
import { NEEDS_ID, NUMBERS_ID, WORK_DONE, reportHeadline } from './model'

export const BRIEF_LINES = 5
const DAY_MS = 24 * 60 * 60 * 1000
const LONGEST_GAP_MS = 7 * DAY_MS

export type BriefLine = BriefItem

export interface BriefInput {
  since: Date
  now?: Date
  schedules?: ScheduleRow[] | null
  pins?: HomePin[]
  updates?: InboxItem[]
  needs?: number
}

const FAILED = new Set(['failed', 'error'])

const plural = (count: number, one: string, many: string) =>
  count === 1 ? `1 ${one}` : `${count} ${many}`

const runHref = (schedule: ScheduleRow, runId: string) =>
  `/agents?open=${encodeURIComponent(schedule.agent_id)}&run=${encodeURIComponent(runId)}`

export function briefWindow(lastLooked: string | null | undefined, now: Date = new Date()): Date {
  const at = lastLooked ? Date.parse(lastLooked) : Number.NaN
  if (!Number.isFinite(at) || at >= now.getTime()) return new Date(now.getTime() - DAY_MS)
  return new Date(Math.max(at, now.getTime() - LONGEST_GAP_MS))
}

const within = (value: string | null | undefined, since: Date, now: Date) => {
  const at = value ? Date.parse(value) : Number.NaN
  return Number.isFinite(at) && at > since.getTime() && at <= now.getTime()
}

function agentLines(schedules: ScheduleRow[], since: Date, now: Date): BriefLine[] {
  const ran = schedules.filter((s) => s.last_run && within(s.last_run.finished_at, since, now))
  if (ran.length === 0) return []
  const failed = ran.filter((s) => FAILED.has(s.last_run!.status))
  const finished = ran.length - failed.length
  const parts = [
    finished > 0 ? `${plural(finished, 'agent', 'agents')} finished` : null,
    failed.length > 0
      ? finished > 0
        ? `${failed.length} failed`
        : `${plural(failed.length, 'agent', 'agents')} failed`
      : null,
  ].filter(Boolean)
  const onlyFailed = failed.length === 1 ? failed[0]! : null
  const lines: BriefLine[] = [
    {
      id: 'agents',
      kind: 'agent',
      text: parts.join(', '),
      href: onlyFailed ? runHref(onlyFailed, onlyFailed.last_run!.id) : '/agents',
      tone: failed.length > 0 ? 'bad' : 'good',
    },
  ]
  const outcome = ran
    .filter((s) => !FAILED.has(s.last_run!.status) && s.last_success?.id === s.last_run!.id)
    .map((s) => ({ schedule: s, headline: reportHeadline(s.last_run!.summary) }))
    .filter((r): r is { schedule: ScheduleRow; headline: string } => {
      return !!r.headline && !WORK_DONE.test(r.headline)
    })
    .sort(
      (a, b) =>
        Date.parse(b.schedule.last_run!.finished_at!) -
        Date.parse(a.schedule.last_run!.finished_at!),
    )[0]
  if (outcome)
    lines.push({
      id: `outcome:${outcome.schedule.id}`,
      kind: 'agent',
      text: `${keepAcronyms(outcome.schedule.name)}: ${outcome.headline.replace(/[.!]+$/, '')}`,
      href: runHref(outcome.schedule, outcome.schedule.last_run!.id),
      tone: 'neutral',
    })
  return lines
}

function updateLines(updates: InboxItem[], since: Date, now: Date): BriefLine[] {
  const fresh = updates.filter(
    (item) => !item.needs_you && !item.read_at && within(item.created_at, since, now),
  )
  const groups: { id: string; items: InboxItem[]; many: (n: number) => string }[] = [
    {
      id: 'shared',
      items: fresh.filter((i) => i.kind === 'artifact_share' || i.kind.endsWith('shared_with_you')),
      many: (n) => `${n} things were shared with you`,
    },
    {
      id: 'watched',
      items: fresh.filter((i) => i.kind === 'artifact_watch'),
      many: (n) => `${n} artifacts you watch changed`,
    },
  ]
  const lines = groups.flatMap(({ id, items, many }) => {
    if (items.length === 0) return []
    const one = items.length === 1 ? items[0]! : null
    return [
      {
        id: `updates:${id}`,
        kind: 'doc' as const,
        text: one ? keepAcronyms(one.title).replace(/[.!]+$/, '') : many(items.length),
        href: one ? `/inbox?tab=updates&item=${encodeURIComponent(one.id)}` : '/inbox?tab=updates',
        tone: 'neutral' as const,
      },
    ]
  })
  const grouped = new Set(groups.flatMap((g) => g.items.map((i) => i.id)))
  const rest = fresh.filter((i) => !grouped.has(i.id)).length
  if (rest > 0)
    lines.push({
      id: 'updates:other',
      kind: 'doc',
      text:
        lines.length > 0
          ? plural(rest, 'other update', 'other updates')
          : plural(rest, 'new update', 'new updates'),
      href: '/inbox?tab=updates',
      tone: 'neutral',
    })
  return lines
}

export function morningBrief({
  since,
  now = new Date(),
  schedules,
  pins,
  updates,
  needs,
}: BriefInput): BriefLine[] {
  const number = pins
    ? biggestMove(pins.filter((pin) => within(pin.last_value?.refreshed_at, since, now)))
    : null
  const needsLine: BriefLine | null =
    needs && needs > 0
      ? {
          id: 'needs',
          kind: 'flag',
          text: needs === 1 ? '1 thing needs you' : `${needs} things need you`,
          href: `#${NEEDS_ID}`,
          tone: 'bad',
        }
      : null
  const changed = [
    ...(number
      ? [
          {
            id: `number:${number.pin.id}`,
            kind: 'metric',
            text: number.said,
            href: `#${NUMBERS_ID}`,
            tone: number.tone,
          } satisfies BriefLine,
        ]
      : []),
    ...updateLines(updates ?? [], since, now),
  ]
  const agents = agentLines(schedules ?? [], since, now)
  const room = BRIEF_LINES - (needsLine ? 1 : 0)
  const body = [...agents, ...changed].slice(0, room)
  if (body.length === 0) return []
  return needsLine ? [...body, needsLine] : body
}
