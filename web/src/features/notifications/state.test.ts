import { describe, expect, it } from 'vitest'
import type { NotificationItem } from './api'
import { rowStatus } from './state'

function submission(extra: Partial<NotificationItem>): NotificationItem {
  return {
    id: 'n1',
    kind: 'store_submission',
    title: 'sales-forecast',
    reason: 'You submitted this item',
    created_at: '2026-10-07T08:00:00Z',
    needs_you: false,
    resolved_by_you: false,
    ...extra,
  }
}

describe('rowStatus for a store verdict', () => {
  it('is blocked when the body says it was blocked', () => {
    expect(rowStatus(submission({ body: 'Blocked by AI review' }))).toBe('blocked')
  })

  it('is blocked when the old title says it was blocked', () => {
    expect(
      rowStatus(submission({ title: '“Sales Helper” was blocked by the automatic review' })),
    ).toBe('blocked')
  })

  it('has no mark for an approved verdict', () => {
    expect(rowStatus(submission({ body: 'Passed review' }))).toBeNull()
  })
})

describe('rowStatus for scheduled attention', () => {
  const sched = (body: string | null) =>
    submission({ kind: 'agent_schedule_attention', body: body ?? undefined })

  it('marks failures', () => {
    expect(rowStatus(sched('Run failed: timed out'))).toBe('blocked')
  })

  it('does not mark an agent that is asking or needs a tool call', () => {
    expect(rowStatus(sched('Asking you a question · Which week?'))).toBeNull()
    expect(rowStatus(sched('Tool call refused'))).toBeNull()
  })
})
