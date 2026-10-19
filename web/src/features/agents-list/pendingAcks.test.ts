import { describe, expect, it } from 'vitest'
import type { ScheduleRow } from '../agent-schedules/types'
import { clearAttention, unsettled, type PendingAck } from './pendingAcks'

const ack = (scheduleId: string, doneAt?: number): PendingAck => ({
  scheduleId,
  agentId: 'a1',
  name: scheduleId,
  lastAt: '2026-10-09T08:00:00Z',
  doneAt,
})

describe('pending handled marks', () => {
  it('keeps subtracting a sent mark until data fetched after it arrives, then stops in the same step', () => {
    const pending = new Map([
      ['s1', ack('s1')],
      ['s2', ack('s2', 1_000)],
    ])
    expect([...unsettled(pending, 500).keys()]).toEqual(['s1', 's2'])
    expect([...unsettled(pending, 1_500).keys()]).toEqual(['s1'])
    expect(unsettled(pending, 500)).toBe(pending)
  })

  it('shows a handled schedule as calm while its mark can still be undone', () => {
    const schedule = {
      id: 's1',
      attention_count: 1,
      attention_run_ids: ['r1'],
      attention_summary: { all_failed: true, count: 1, last_status: 'failed' },
      last_run: { id: 'r1', status: 'failed', acknowledged_at: null },
    } as unknown as ScheduleRow
    const calm = clearAttention(schedule, '2026-10-11T08:00:00Z')
    expect(calm.attention_count).toBe(0)
    expect(calm.attention_summary).toBeNull()
    expect(calm.attention_run_ids).toEqual([])
    expect(calm.last_run?.acknowledged_at).toBe('2026-10-11T08:00:00Z')
    expect(schedule.attention_count).toBe(1)
  })
})
