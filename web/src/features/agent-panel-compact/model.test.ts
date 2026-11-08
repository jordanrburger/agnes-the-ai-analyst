import { describe, expect, it } from 'vitest'
import { budgetFigures } from './model'

describe('budgetFigures', () => {
  it('counts pending payments as spent and names the monthly window', () => {
    expect(
      budgetFigures({
        amount_usd: '20.00',
        period: 'monthly',
        settled_usd: '4.00',
        pending_usd: '1.00',
      }),
    ).toEqual({ spentShare: 25, label: '$5.00 of $20.00 this month' })
  })

  it('caps the bar at a full budget', () => {
    expect(
      budgetFigures({ amount_usd: '10', period: 'one_off', settled_usd: '12', pending_usd: null })
        .spentShare,
    ).toBe(100)
  })
})
