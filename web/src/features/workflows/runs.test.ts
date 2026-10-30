import { describe, expect, it } from 'vitest'
import { money } from './runs'

describe('money', () => {
  it('shows cents for round amounts and keeps the precision a small amount needs', () => {
    expect(money('0.5')).toBe('$0.50')
    expect(money('0.5000')).toBe('$0.50')
    expect(money('0.026')).toBe('$0.026')
    expect(money('0.0263')).toBe('$0.0263')
    expect(money('0.00004')).toBe('$0.00')
    expect(money('0')).toBe('$0.00')
    expect(money('1')).toBe('$1.00')
    expect(money('13')).toBe('$13.00')
    expect(money('-0.2')).toBe('$-0.20')
    expect(money('NaN')).toBe('$NaN')
    expect(money('0.99995')).toBe('$1.00')
  })
})
