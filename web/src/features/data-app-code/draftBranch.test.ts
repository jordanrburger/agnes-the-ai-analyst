import { describe, expect, it } from 'vitest'
import { draftBranchFor, isMyDraftBranch } from './draftBranch'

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

  it('never names a draft after main or live', () => {
    expect(draftBranchFor('main@x.io')).toBe('main-draft')
    expect(draftBranchFor('Agnes.Live@x.io')).toBe('agnes-live-draft')
  })

  it('counts a numbered second draft as the same person', () => {
    expect(isMyDraftBranch('ana-novak-2', 'ana.novak@x.io')).toBe(true)
    expect(isMyDraftBranch('ana-novak-10', 'ana.novak@x.io')).toBe(false)
    expect(isMyDraftBranch('init', 'ana.novak@x.io')).toBe(false)
  })
})
