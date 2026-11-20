import { describe, expect, it } from 'vitest'
import { draftBranchFor } from './draftBranch'

describe('draftBranchFor', () => {
  it('derives a draft branch from the email', () => {
    expect(draftBranchFor('Ana.Novak@x.io')).toBe('ana-novak')
  })

  it('trims to 20 characters and never starts or ends with a dash', () => {
    expect(draftBranchFor('a.very.long.person.name.indeed@x.io')).toBe('a-very-long-person-n')
    expect(draftBranchFor('+x+@x.io')).toBe('x')
  })

  it('falls back when nothing usable is left', () => {
    expect(draftBranchFor('@x.io')).toBe('draft')
  })
})
