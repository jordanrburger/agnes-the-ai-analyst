import { describe, expect, it } from 'vitest'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentIndexRow } from './model'
import { byNextRun, nextRunSlot } from './nextRun'
import { clock } from '../../patterns'
import { whenShort } from './when'

const NOW = new Date(2026, 9, 12, 12, 0)
const iso = (minutes: number) => new Date(NOW.getTime() + minutes * 60_000).toISOString()

const agent = (id: string, o: Partial<AgentIndexRow> = {}) =>
  ({
    id,
    name: id,
    attention: 0,
    asking: 0,
    failed: false,
    running: false,
    stuck: false,
    status: 'ready',
    ownership: { kind: 'mine', owner_active: true },
    ...o,
  }) as AgentIndexRow

const schedule = (agentId: string, o: Partial<ScheduleRow> = {}) =>
  ({ id: `s-${agentId}`, agent_id: agentId, enabled: true, next_run_at: null, ...o }) as ScheduleRow

describe('agents by their next run', () => {
  it('reads the next run in the reader’s clock, and says a stuck run’s age instead', () => {
    const later = byNextRun(
      [agent('a')],
      new Map([['a', [schedule('a', { next_run_at: iso(150) })]]]),
      NOW,
    ).active[0]!
    expect(nextRunSlot(later, NOW)).toEqual({ problem: null, words: whenShort(iso(150), NOW) })
    const stuck = byNextRun(
      [agent('b', { attention: 1, running: true, stuck: true })],
      new Map([
        [
          'b',
          [
            schedule('b', {
              next_run_at: iso(60),
              last_run: { id: 'r', status: 'running', started_at: iso(-39 * 60) },
            } as Partial<ScheduleRow>),
          ],
        ],
      ]),
      NOW,
    ).active[0]!
    expect(nextRunSlot(stuck, NOW).words).toBe('Running 39 h')
    expect(nextRunSlot(stuck, NOW).problem).toEqual({ tone: 'stuck', label: 'Running too long' })
  })

  it('marks the same problem the agent’s row says, and nothing for a calm agent', () => {
    const problem = (o: Partial<AgentIndexRow>) =>
      byNextRun([agent('a', o)], new Map([['a', [schedule('a', { next_run_at: iso(60) })]]]), NOW)
        .active[0]!.problem
    expect(problem({})).toBeNull()
    expect(problem({ running: true })).toBeNull()
    expect(problem({ attention: 1, failed: true })).toEqual({ tone: 'failed', label: 'Failed' })
    expect(problem({ failed: true })).toEqual({ tone: 'failed', label: 'Failed' })
    expect(problem({ attention: 2, asking: 1, failed: true })).toEqual({
      tone: 'needs-you',
      label: 'Needs you',
    })
    expect(problem({ attention: 1, running: true, stuck: true })).toEqual({
      tone: 'stuck',
      label: 'Running too long',
    })
  })

  it('says Due now just after the planned time and Late once it has slipped', () => {
    const at = (minutes: number) =>
      nextRunSlot(
        byNextRun(
          [agent('a')],
          new Map([['a', [schedule('a', { next_run_at: iso(minutes) })]]]),
          NOW,
        ).active[0]!,
        NOW,
      ).words
    expect(at(-2)).toBe('Due now')
    expect(at(-30)).toBe(`Late · ${clock(new Date(iso(-30)))}`)
  })

  it('leaves out agents with no schedules and puts paused-only ones apart', () => {
    const result = byNextRun(
      [agent('none'), agent('paused'), agent('live')],
      new Map([
        ['paused', [schedule('paused', { enabled: false })]],
        ['live', [schedule('live', { next_run_at: iso(10) })]],
      ]),
    )
    expect(result.active.map((i) => i.agent.id)).toEqual(['live'])
    expect(result.paused.map((a) => a.id)).toEqual(['paused'])
  })
})
