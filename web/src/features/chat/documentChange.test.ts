import { describe, expect, it } from 'vitest'
import { changedLabel, changedTitle, shortPerson } from './documentChange'

const NOW = new Date('2026-11-27T10:00:00Z')

describe('document change line', () => {
  it('shortens a plain given name and surname, and leaves anything else whole', () => {
    expect(shortPerson('Anna Fields')).toBe('A. Fields')
    expect(shortPerson(' Petr  Novák ')).toBe('P. Novák')
    expect(shortPerson('Marie Anna Dvořáková')).toBe('M. Dvořáková')
    expect(shortPerson('Jana van der Berg')).toBe('Jana van der Berg')
    expect(shortPerson('Fields, Anna')).toBe('Fields, Anna')
    expect(shortPerson('anna@example.com')).toBe('anna@example.com')
    expect(shortPerson('SharePoint App')).toBe('SharePoint App')
    expect(shortPerson('Admin')).toBe('Admin')
  })

  it('says a recent change relatively and an older one as a date', () => {
    expect(changedLabel('2026-11-26T08:00:00Z', NOW)).toBe('Yesterday')
    expect(changedLabel('2026-11-24T10:00:00Z', NOW)).toBe('3 days ago')
    expect(changedLabel('2026-10-06T14:32:00+00:00', NOW)).toMatch(/2026/)
    expect(changedLabel('2026-10-06T14:32:00+00:00', NOW)).not.toMatch(/:/)
    expect(changedLabel('not a date', NOW)).toBe('')
  })

  it('names the exact time and the full name on hover', () => {
    expect(changedTitle('2026-10-06T14:32:00+00:00', 'Anna Fields')).toMatch(
      /^Last changed .*2026.* by Anna Fields$/,
    )
    expect(changedTitle('2026-10-06T14:32:00+00:00', null)).not.toMatch(/ by /)
  })
})
