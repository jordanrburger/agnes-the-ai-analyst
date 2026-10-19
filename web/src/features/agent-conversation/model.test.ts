import { describe, expect, it } from 'vitest'
import type { AgentIndexRow } from '../agents-list/model'
import type { ScheduleRow } from '../agent-schedules/types'
import { rowStatus } from '../agents-list/model'
import { asConversationDetail, statusLine } from './model'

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

  it('keeps only the most urgent word on a phone', () => {
    const now = new Date()
    expect(
      statusLine(agent({ asking: 1, attention: 1, running: true }), [schedule], now, true),
    ).toBe('Needs you')
    expect(statusLine(agent({ attention: 1, running: true, stuck: true }), [], now, true)).toBe(
      'Running too long',
    )
    expect(statusLine(agent({}), [schedule], now, true)).toBe('')
  })

  it('says who shared it with you', () => {
    const shared = agent({
      mine: false,
      ownership: { kind: 'shared', owner_name: 'Finn Okafor', owner_active: true } as never,
    })
    expect(statusLine(shared, [])).toBe('Shared by Finn Okafor · works when you ask')
  })
})

describe('conversation event detail', () => {
  it('reads a detail and ignores null', () => {
    expect(asConversationDetail(null)).toBeNull()
    expect(
      asConversationDetail({ agentId: 'a1', agentSlug: 's', sessionId: 'x', readOnly: true }),
    ).toMatchObject({ agentId: 'a1', readOnly: true, liveSessionId: null })
  })
})
