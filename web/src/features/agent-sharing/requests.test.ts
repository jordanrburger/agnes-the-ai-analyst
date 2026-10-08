import { describe, expect, it } from 'vitest'
import { ageText, isStale } from './requests'
import { withRequestCount } from './api'

const H = 3_600_000

describe('ageText', () => {
  it('reads as hours under a day and days after', () => {
    expect(ageText(10 * 60_000)).toBe('<1 h')
    expect(ageText(5 * H)).toBe('5 h')
    expect(ageText(23.9 * H)).toBe('23 h')
    expect(ageText(24 * H)).toBe('1 day')
    expect(ageText(75 * H)).toBe('3 days')
  })

  it('flags two days and over', () => {
    expect(isStale(47 * H)).toBe(false)
    expect(isStale(48 * H)).toBe(true)
  })
})

describe('withRequestCount', () => {
  const tabs = [
    { label: 'All agents', href: '/admin/agents', active: false },
    { label: 'Requests', href: '/admin/agents/requests', active: true },
  ]
  it('puts the number on the Requests tab only', () => {
    expect(withRequestCount(tabs, 7).map((t) => t.count)).toEqual([undefined, 7])
  })
  it('adds nothing at zero or when unknown', () => {
    expect(withRequestCount(tabs, 0)).toEqual(tabs)
    expect(withRequestCount(tabs, null)).toEqual(tabs)
  })
})
