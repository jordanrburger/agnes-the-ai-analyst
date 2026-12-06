import { describe, expect, it } from 'vitest'
import {
  SPENDING_MESSAGES,
  createRequest,
  parseUsd,
  updateRequest,
  type Mandate,
} from './spendingModel'

const mandate = {
  id: 'm1',
  agent_id: 'a1',
  amount_usd: '5',
  expires_at: '2026-11-30T23:59:59Z',
  per_purchase_cap_usd: null,
  revision: 3,
  task: 'Buy weather data',
} as unknown as Mandate

describe('spending', () => {
  it('validates a new budget and sends the expiry as the end of that day', () => {
    expect(parseUsd('1.1234567')).toBeNull()
    const form = { amount: '5', period: 'none' as const, expires: '2026-12-01', cap: '', task: '' }
    expect(createRequest(form, 'a1')).toMatchObject({
      error: SPENDING_MESSAGES.task_required,
      field: 'task',
    })
    expect(createRequest({ ...form, task: 'x' }, 'a1').body).toMatchObject({
      expires_at: '2026-12-01T23:59:59Z',
      session_id: null,
    })
  })

  it('sends only changed fields with the revision, and refuses an edit that changes nothing', () => {
    const same = { amount: '5', cap: '', expires: '2026-11-30', task: 'Buy weather data' }
    expect(updateRequest(same, mandate).error).toBe(SPENDING_MESSAGES.no_changes)
    expect(updateRequest({ ...same, amount: '7' }, mandate).body).toEqual({
      expected_revision: 3,
      amount_usd: '7',
    })
  })
})
