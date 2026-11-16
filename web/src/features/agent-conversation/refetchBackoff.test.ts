import { describe, expect, it } from 'vitest'
import { backoffMs, pollEvery } from './refetchBackoff'

describe('refetch backoff', () => {
  it('keeps the base interval while nothing has failed', () => {
    expect(backoffMs(30_000, 0)).toBe(30_000)
  })

  it('doubles after each failure and stops at five minutes', () => {
    expect(backoffMs(30_000, 1)).toBe(60_000)
    expect(backoffMs(30_000, 2)).toBe(120_000)
    expect(backoffMs(30_000, 20)).toBe(300_000)
  })

  it('does not poll when polling is off', () => {
    expect(pollEvery(false)({ state: { status: 'error', errorUpdateCount: 3 } })).toBe(false)
  })

  it('polls slower for a query that keeps failing', () => {
    expect(pollEvery(30_000)({ state: { status: 'error', errorUpdateCount: 2 } })).toBe(120_000)
  })

  it('returns to the base interval once a request succeeds again', () => {
    expect(pollEvery(30_000)({ state: { status: 'success', errorUpdateCount: 2 } })).toBe(30_000)
  })
})
