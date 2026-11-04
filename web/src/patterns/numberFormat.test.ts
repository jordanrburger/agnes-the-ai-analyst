import { describe, expect, it } from 'vitest'
import { formatBytes, formatMoney, formatNumber, formatPercent, formatUsd } from './numberFormat'

const grouped = (n: number) => new Intl.NumberFormat().format(n)

describe('numberFormat', () => {
  it('formats a number in the locale, with optional fraction digits', () => {
    expect(formatNumber(12345)).toBe(grouped(12345))
    expect(formatNumber(1.25, { digits: 1 })).toBe(
      new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 }).format(1.25),
    )
    expect(formatNumber(2, { digits: 2, fixed: true })).toMatch(/^2.00$/)
  })

  it('formats bytes in binary units with one fraction digit at most', () => {
    expect(formatBytes(512)).toBe('512 B')
    expect(formatBytes(1536)).toMatch(/^1.5 KB$/)
    expect(formatBytes(1024 * 1024)).toBe('1 MB')
    expect(formatBytes(1500, { down: true })).toMatch(/^1.4 KB$/)
  })

  it('formats a ratio as a percent and an amount as US dollars', () => {
    expect(formatPercent(0.5)).toMatch(/^50\s?%$/)
    expect(formatPercent(0.1234, { digits: 1 })).toMatch(/^12.3\s?%$/)
    expect(formatUsd(3)).toContain('3.00')
    expect(formatMoney(4_820_000, 'eur', { digits: 2, compact: true })).toMatch(/4\.82\s?M/)
    expect(formatMoney(4_820_000, 'eur', { digits: 2, compact: true })).toContain('€')
    expect(formatMoney(100, 'JPY')).not.toMatch(/\.00/)
    expect(formatMoney(1, 'USD', { minDigits: 0 })).not.toMatch(/\.00/)
  })
})
