import { describe, expect, it } from 'vitest'
import { entry, SECTION } from './fixtures'
import { ledger, needsSignIn, skillsToAdd, whatItDoes } from './LibraryHome'

const skill = (id: string, installed: number, overrides = {}) =>
  entry(
    id,
    { usage: { installed } as never, ...overrides },
    { section: { ...SECTION, key: 'skill' } },
  )

const connection = (id: string, state: string) =>
  entry(
    id,
    { stack_state: 'in_stack', stack_locked: true },
    { section: { ...SECTION, key: 'mcp_source' }, connection: { scope: 'per_user', state } },
  )

describe('library home', () => {
  it('suggests the most used skills that are not added yet', () => {
    const picks = skillsToAdd([
      skill('rare', 1),
      skill('popular', 9),
      skill('added', 20, { stack_state: 'in_stack' }),
      skill('required', 30, { stack_state: 'in_stack', stack_locked: true }),
    ])
    expect(picks.map((e) => e.id)).toEqual(['popular', 'rare'])
  })

  it('lists only connections that still need a sign-in', () => {
    const rows = [connection('a', 'sign_in_needed'), connection('b', 'connected')]
    expect(needsSignIn(rows).map((e) => e.id)).toEqual(['a'])
  })

  it('counts what agents can use, and how many tools are ready', () => {
    const out = ledger([
      entry('f1'),
      skill('s', 1, { stack_state: 'in_stack' }),
      connection('a', 'sign_in_needed'),
      connection('b', 'connected'),
    ])
    expect(out.map((c) => c.view)).toEqual(['files', 'skills', 'connections'])
    const tools = out.find((c) => c.view === 'connections')
    expect([tools?.count, tools?.of]).toEqual([1, 2])
  })

  it('says what a skill does from its own line, else the first sentence of its description', () => {
    expect(whatItDoes(skill('a', 0, { what_it_does: 'Charts any table.' }))).toBe(
      'Charts any table.',
    )
    expect(
      whatItDoes({ ...skill('b', 0), description: 'Builds charts. Covers three layers.' }),
    ).toBe('Builds charts.')
  })
})
