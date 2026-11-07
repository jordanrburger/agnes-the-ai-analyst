import { describe, expect, it } from 'vitest'
import type { AgentIndexRow } from '../agents-list/model'
import type { ScheduleRow } from '../agent-schedules/types'
import { rowStatus } from '../agents-list/model'
import { STATUS_WORDS, TASK_WAITING_END } from '../../patterns/statusWords'
import { panelConversationOf, statusLine, waitingOnHandoff } from './model'

const agent = (over: Partial<AgentIndexRow> = {}): AgentIndexRow =>
  ({
    id: 'a1',
    name: 'Close checker',
    slug: 'close-checker',
    status: 'ready',
    mine: true,
    editable: true,
    attention: 0,
    asking: 0,
    running: false,
    failed: false,
    stuck: false,
    ownership: { kind: 'mine', owner_name: null, owner_active: true },
    ...over,
  }) as AgentIndexRow

const schedule = { enabled: true, next_run_at: '2099-01-05T08:00:00Z' } as ScheduleRow

describe('conversation header status line', () => {
  it('leads with the same word as the agent’s row, then a run in progress, then the next run', () => {
    const churn = agent({ failed: true, attention: 1 })
    expect(statusLine(churn, [schedule]).startsWith(`${rowStatus(churn)!.label} · Next run `)).toBe(
      true,
    )
    expect(statusLine(agent({ failed: true, attention: 1, running: true }), [])).toBe(
      'Failed · Running',
    )
    expect(statusLine(agent({ asking: 1, attention: 1, running: true }), [])).toBe(
      'Needs you · Running',
    )
    expect(statusLine(agent({ running: true }), [])).toBe('Running')
    expect(statusLine(agent({}), [])).toBe('')
  })

  it('says Running too long for a stuck run, never a calm Running', () => {
    const emea = agent({ attention: 1, running: true, stuck: true })
    expect(statusLine(emea, [])).toBe('Running too long')
    expect(statusLine(emea, [])).toBe(rowStatus(emea)!.label)
  })

  it('puts an unanswered question before a failed run', () => {
    expect(statusLine(agent({ failed: true, attention: 2, asking: 1 }), [])).toBe('Needs you')
  })

  it('waits on a handoff only when no run is active, even for a paused routine, and never for a draft', () => {
    const waiting = { enabled: false, last_run: { end_reason: TASK_WAITING_END } } as ScheduleRow
    expect(waitingOnHandoff(agent({}), [waiting])).toBe(true)
    expect(statusLine(agent({}), [waiting])).toBe(STATUS_WORDS.waiting)
    expect(statusLine(agent({ running: true }), [waiting])).not.toContain(STATUS_WORDS.waiting)
    expect(waitingOnHandoff(agent({ running: true }), [waiting])).toBe(false)
    expect(rowStatus(agent({ running: true }))?.tone).toBe('running')
    expect(waitingOnHandoff(agent({ status: 'draft' }), [waiting])).toBe(false)
  })

  it('says who shared it with you', () => {
    const shared = agent({
      mine: false,
      ownership: { kind: 'shared', owner_name: 'Finn Okafor', owner_active: true } as never,
    })
    expect(statusLine(shared, [])).toBe('Shared by Finn Okafor · works when you ask')
  })
})

describe('panelConversationOf', () => {
  it('drops malformed artifact rows from the chat frame', () => {
    const got = panelConversationOf({
      sessionId: 's1',
      beside: true,
      artifacts: [{ artifact_id: 'a', roles: [] }, { artifact_id: 3 }, null, 'x'],
      saves: [
        { path: 'p', stamp: 's', state: { status: 'saving' } },
        { path: 'p', stamp: 's', state: { status: 'saved' } },
      ],
    })
    expect(got.saves).toHaveLength(1)
    expect(got.sessionId).toBe('s1')
    expect(got.beside).toBe(true)
    expect(got.artifacts).toHaveLength(1)
  })
})
