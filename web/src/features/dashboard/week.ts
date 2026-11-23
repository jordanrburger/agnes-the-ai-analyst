import type { WeekTimelineMark } from '../../patterns/WeekTimeline'
import { keepAcronyms } from '../../patterns'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentIndexRow } from '../agents-list/model'
import type { DigestLine } from '../agent-fixes/digest'

export const WEEK_RUNS_KEY = 'agent-runs-week'
export const WEEK_LANES = 5
const DAY_MS = 24 * 60 * 60 * 1000
const WEEK_MS = 7 * DAY_MS

export type WeekMark = WeekTimelineMark

export interface WeekDot {
  key: string
  agentId: string
  at: Date
  mark: WeekMark
  title: string
  href?: string
}

export interface WeekLane {
  agentId: string
  name: string
  agent?: AgentIndexRow
  dots: WeekDot[]
}

export interface WeekTally {
  runs: number
  reports: number
  needs: number
  running: number
}

export function weekStart(now: Date): Date {
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  start.setDate(start.getDate() - ((start.getDay() + 6) % 7))
  return start
}

export function weekShare(at: Date, start: Date): number {
  return Math.min(1, Math.max(0, (at.getTime() - start.getTime()) / WEEK_MS))
}

export function markOf(line: DigestLine): WeekMark {
  if (line.bucket === 'running') return 'running'
  if (line.bucket !== 'finished' || line.run.needs_attention) return 'needs'
  return line.run.report_kind === 'findings' ? 'report' : 'done'
}

const runTime = (line: DigestLine) => line.run.started_at ?? line.run.finished_at

export const lastWeekStart = (now: Date) => {
  const start = weekStart(now)
  start.setDate(start.getDate() - 7)
  return start
}

export function weekDots(
  lines: DigestLine[],
  schedules: ScheduleRow[] | null | undefined,
  now: Date,
  start: Date = weekStart(now),
): WeekDot[] {
  const end = start.getTime() + WEEK_MS
  const ran = lines.flatMap((line): WeekDot[] => {
    const at = runTime(line)
    if (!at) return []
    const when = new Date(at)
    if (when < start || when.getTime() >= end) return []
    return [
      {
        key: line.key,
        agentId: line.run.agent_id,
        at: when,
        mark: markOf(line),
        title: line.detail,
        href: line.href,
      },
    ]
  })
  const next = (schedules ?? []).flatMap((schedule): WeekDot[] => {
    if (!schedule.enabled || !schedule.next_run_at) return []
    const when = new Date(schedule.next_run_at)
    if (when.getTime() <= now.getTime() || when.getTime() >= end) return []
    return [
      {
        key: `next:${schedule.id}`,
        agentId: schedule.agent_id,
        at: when,
        mark: 'next',
        title: keepAcronyms(schedule.name),
      },
    ]
  })
  return [...ran, ...next].sort((a, b) => a.at.getTime() - b.at.getTime())
}

export function weekLanes(
  dots: WeekDot[],
  agents: AgentIndexRow[] | null | undefined,
  schedules: ScheduleRow[] | null | undefined,
  limit = WEEK_LANES,
): WeekLane[] {
  const byAgent = new Map((agents ?? []).map((agent) => [agent.id, agent]))
  const lanes = new Map<string, WeekLane>()
  for (const dot of dots) {
    const lane = lanes.get(dot.agentId) ?? {
      agentId: dot.agentId,
      name: keepAcronyms(
        byAgent.get(dot.agentId)?.name ??
          schedules?.find((row) => row.agent_id === dot.agentId)?.name ??
          'An agent',
      ),
      agent: byAgent.get(dot.agentId),
      dots: [],
    }
    lane.dots.push(dot)
    lanes.set(dot.agentId, lane)
  }
  const weight = (lane: WeekLane) =>
    lane.dots.filter((dot) => dot.mark === 'needs' || dot.mark === 'running').length * 100 +
    lane.dots.filter((dot) => dot.mark !== 'next').length
  return [...lanes.values()].sort((a, b) => weight(b) - weight(a)).slice(0, limit)
}

export function weekTally(dots: WeekDot[]): WeekTally {
  const ran = dots.filter((dot) => dot.mark !== 'next')
  return {
    runs: ran.length,
    reports: ran.filter((dot) => dot.mark === 'report').length,
    needs: ran.filter((dot) => dot.mark === 'needs').length,
    running: ran.filter((dot) => dot.mark === 'running').length,
  }
}

export function firstPick(dots: WeekDot[]): WeekDot | undefined {
  const latest = (mark: WeekMark) => dots.filter((dot) => dot.mark === mark).at(-1)
  return latest('needs') ?? latest('running') ?? latest('report') ?? latest('done')
}
