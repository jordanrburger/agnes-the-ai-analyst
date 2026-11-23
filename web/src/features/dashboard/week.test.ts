import { describe, expect, it } from 'vitest'
import type { DigestLine } from '../agent-fixes/digest'
import type { ScheduleRow } from '../agent-schedules/types'
import {
  firstPick,
  lastWeekStart,
  markOf,
  weekDots,
  weekLanes,
  weekShare,
  weekStart,
  weekTally,
} from './week'

const NOW = new Date(2026, 10, 19, 13, 0)

function line(
  agent: string,
  day: number,
  hour: number,
  over: Partial<DigestLine['run']> = {},
  bucket: DigestLine['bucket'] = 'finished',
): DigestLine {
  const started = new Date(2026, 10, 16 + day, hour).toISOString()
  return {
    key: `${agent}-${day}-${hour}`,
    run: {
      id: `${agent}-${day}-${hour}`,
      agent_id: agent,
      status: 'succeeded',
      started_at: started,
      finished_at: started,
      needs_attention: false,
      report_kind: 'none',
      ...over,
    } as DigestLine['run'],
    agent: undefined,
    name: agent,
    bucket,
    tone: 'ready',
    detail: `${agent} on ${day}`,
    href: `/agents?open=${agent}`,
    fix: null,
  }
}

describe('the week of agent work', () => {
  it('starts the week on Monday at midnight', () => {
    expect(weekStart(NOW)).toEqual(new Date(2026, 10, 16))
    expect(weekStart(new Date(2026, 10, 22, 23))).toEqual(new Date(2026, 10, 16))
    expect(weekShare(new Date(2026, 10, 19, 12), weekStart(NOW))).toBeCloseTo(3.5 / 7)
  })

  it('reads last week on a Monday before anything has run, without this week’s schedule', () => {
    const monday = new Date(2026, 10, 23, 8)
    const lines = [line('a', 2, 7), line('a', 7, 9, {}, 'running')]
    const schedules = [
      {
        id: 's1',
        agent_id: 'a',
        name: 'Daily scan',
        enabled: true,
        next_run_at: new Date(2026, 10, 23, 12).toISOString(),
      },
    ] as unknown as ScheduleRow[]
    expect(lastWeekStart(monday)).toEqual(new Date(2026, 10, 16))
    expect(weekDots(lines, schedules, monday, lastWeekStart(monday)).map((dot) => dot.key)).toEqual(
      ['a-2-7'],
    )
  })

  it('marks reports, runs that need you and running work', () => {
    expect(markOf(line('a', 0, 7, { report_kind: 'findings' }))).toBe('report')
    expect(markOf(line('a', 0, 7))).toBe('done')
    expect(markOf(line('a', 0, 7, { needs_attention: true }))).toBe('needs')
    expect(markOf(line('a', 0, 7, {}, 'failed'))).toBe('needs')
    expect(markOf(line('a', 0, 7, {}, 'running'))).toBe('running')
  })

  it('adds the next scheduled run when it falls later this week', () => {
    const schedules = [
      {
        id: 's1',
        agent_id: 'a',
        name: 'Daily scan',
        enabled: true,
        next_run_at: new Date(2026, 10, 20, 7).toISOString(),
      },
      {
        id: 's2',
        agent_id: 'b',
        name: 'Next week',
        enabled: true,
        next_run_at: new Date(2026, 10, 24, 7).toISOString(),
      },
      {
        id: 's3',
        agent_id: 'c',
        name: 'Paused',
        enabled: false,
        next_run_at: new Date(2026, 10, 20, 7).toISOString(),
      },
    ] as ScheduleRow[]
    const dots = weekDots([line('a', 0, 7)], schedules, NOW)
    expect(dots.map((dot) => dot.mark)).toEqual(['done', 'next'])
    expect(weekTally(dots)).toEqual({ runs: 1, reports: 0, needs: 0, running: 0 })
  })

  it('drops runs from before Monday', () => {
    expect(weekDots([line('a', -1, 7)], [], NOW)).toEqual([])
  })

  it('puts agents with something waiting first and opens on what needs you', () => {
    const dots = weekDots(
      [
        line('busy', 0, 7),
        line('busy', 1, 7),
        line('busy', 2, 7),
        line('stuck', 1, 9, { needs_attention: true }),
        line('reporter', 2, 8, { report_kind: 'findings' }),
      ],
      [],
      NOW,
    )
    expect(weekLanes(dots, [], []).map((lane) => lane.agentId)).toEqual([
      'stuck',
      'busy',
      'reporter',
    ])
    expect(firstPick(dots)?.agentId).toBe('stuck')
    expect(weekLanes(dots, [], [], 2)).toHaveLength(2)
  })
})
