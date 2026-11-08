import { describe, expect, it } from 'vitest'
import { budgetFigures, spendableBudgets } from './model'

describe('budgetFigures', () => {
  it('counts pending payments as spent and flags the monthly window', () => {
    expect(
      budgetFigures({
        amount_usd: '20.00',
        period: 'monthly',
        settled_usd: '4.00',
        pending_usd: '1.00',
      }),
    ).toEqual({ spentShare: 25, spent: 5, amount: 20, monthly: true })
  })

  it('caps the bar at a full budget', () => {
    expect(
      budgetFigures({ amount_usd: '10', period: 'one_off', settled_usd: '12', pending_usd: null })
        .spentShare,
    ).toBe(100)
  })
})

describe('spendableBudgets', () => {
  const now = Date.parse('2026-11-08T12:00:00Z')
  const mandate = (id: string, status: string, expires_at: string) => ({ id, status, expires_at })

  it('drops a mandate whose expiry has passed even though its status is still active', () => {
    const kept = spendableBudgets(
      [
        mandate('live', 'active', '2026-11-09T00:00:00Z'),
        mandate('lapsed', 'active', '2026-11-08T11:59:59Z'),
        mandate('revoked', 'revoked', '2026-12-01T00:00:00Z'),
      ],
      now,
    )
    expect(kept.map((m) => m.id)).toEqual(['live'])
  })
})
