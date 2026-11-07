import { describe, expect, it } from 'vitest'
import { budgetFigures, parseTokenCap } from './model'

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

describe('parseTokenCap', () => {
  it('reads an empty field or zero as no cap', () => {
    expect(parseTokenCap(' ')).toEqual({ ok: true, value: null })
    expect(parseTokenCap('0')).toEqual({ ok: true, value: null })
  })

  it('accepts grouped digits and refuses anything else', () => {
    expect(parseTokenCap('2,000,000')).toEqual({ ok: true, value: 2000000 })
    expect(parseTokenCap('1.5m')).toEqual({ ok: false })
  })
})
