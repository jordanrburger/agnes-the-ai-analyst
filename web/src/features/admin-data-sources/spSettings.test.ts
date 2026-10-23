import { describe, expect, it } from 'vitest'
import { certificateRows, scheduleValue, shardPlan } from './spSettings'

describe('scheduleValue', () => {
  it('maps the choice to the stored cadence and refuses an empty custom one', () => {
    expect(scheduleValue('instance', '')).toBeNull()
    expect(scheduleValue('off', '')).toBe('off')
    expect(scheduleValue('custom', ' every 6h ')).toBe('every 6h')
    expect(scheduleValue('custom', '  ')).toBeInstanceOf(Error)
  })
})

describe('certificateRows', () => {
  it('marks an expired certificate as a problem', () => {
    const rows = certificateRows({
      origin: 'vault',
      auth_method: 'certificate',
      thumbprint_x5t: 'abc',
      not_after: '2026-01-01T00:00:00+00:00',
      expires_in_days: -3,
      status: 'expired',
    })
    expect(rows.find((r) => r.key === 'expires')?.tone).toBe('danger')
  })
})

describe('shardPlan', () => {
  it('sums the expected documents across shards', () => {
    const plan = shardPlan({
      mode: 'sharded',
      shards: [
        { label: 'A', expected: 10, targets_count: 1 },
        { label: 'B', expected: 5, targets_count: 2 },
      ],
    })
    expect(plan.inline).toBe(false)
    expect(plan.total).toBe(15)
  })
})
