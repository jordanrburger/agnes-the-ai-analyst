import { describe, expect, it } from 'vitest'
import { LOGO, tintTo } from './avatarBody'

describe('tintTo', () => {
  it("turns the logo's glass to an agent colour and keeps its light-to-deep order", () => {
    const amber = tintTo('#f59e0b')
    expect(Object.keys(amber)).toEqual(Object.keys(LOGO))
    for (const hex of Object.values(amber)) expect(hex).toMatch(/^#[0-9a-f]{6}$/)
    const lum = (hex: string) =>
      parseInt(hex.slice(1, 3), 16) + parseInt(hex.slice(3, 5), 16) + parseInt(hex.slice(5, 7), 16)
    expect(lum(amber.mint)).toBeGreaterThan(lum(amber.indigo))
    expect(amber.blue).not.toBe(LOGO.blue)
  })
})
