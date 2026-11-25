import { describe, expect, it } from 'vitest'
import { AGENT_COLORS } from './identityColors'
import { personColor, personInitials } from './PersonAvatar'

describe('personInitials', () => {
  it('takes the first and last word of a name', () => {
    expect(personInitials({ name: 'Dana Lee' })).toBe('DL')
    expect(personInitials({ name: 'Ana María de la Ruiz' })).toBe('AR')
  })

  it('reads a dotted email when there is no name', () => {
    expect(personInitials({ email: 'marek.novak@example.com' })).toBe('MN')
    expect(personInitials({ name: 'marek.novak@example.com' })).toBe('MN')
  })

  it('uses two letters of a single word', () => {
    expect(personInitials({ email: 'dana@example.com' })).toBe('DA')
  })

  it('keeps one letter below 20px', () => {
    expect(personInitials({ name: 'Dana Lee' }, 16)).toBe('D')
  })

  it('keeps accented and non-Latin letters', () => {
    expect(personInitials({ name: 'Jiří Švec' })).toBe('JŠ')
    expect(personInitials({ name: '王 小明' })).toBe('王小')
  })

  it('falls back to a question mark when nothing names the person', () => {
    expect(personInitials({})).toBe('?')
    expect(personInitials({ name: '  ', email: null })).toBe('?')
  })
})

describe('personColor', () => {
  it('gives one person the same colour whether known by name or email', () => {
    expect(personColor({ name: 'Dana Lee', email: 'Dana@Example.com' })).toBe(
      personColor({ email: 'dana@example.com' }),
    )
  })

  it('spreads people across the ten identity hues', () => {
    const names = new Set(
      Array.from({ length: 400 }, (_, i) => personColor({ email: `p${i}@example.com` }).name),
    )
    expect([...names].sort()).toEqual(AGENT_COLORS.map((c) => c.name).sort())
  })
})
