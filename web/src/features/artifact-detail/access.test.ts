import { describe, expect, it } from 'vitest'
import { addPersonProblem, passwordProblem, reachChoices, reachOf } from './access'

describe('reachOf', () => {
  it('reads the reach from visibility and the instance audience', () => {
    expect(reachOf({ id: 'a', visibility: 'public' })).toBe('public')
    expect(reachOf({ id: 'a', visibility: 'public' }, false)).toBe('private')
    expect(reachOf({ id: 'a', visibility: 'instance', instance_audience: 'everyone' })).toBe(
      'everyone',
    )
    expect(reachOf({ id: 'a', visibility: 'instance', instance_audience: 'shared' })).toBe(
      'private',
    )
  })

  it('leaves the public link out when the instance turns it off', () => {
    expect(reachChoices('Agnes', false).map((c) => c.value)).toEqual(['everyone', 'private'])
  })
})

describe('access validation', () => {
  it('needs a password for a public link that requires one', () => {
    expect(passwordProblem('public', true, '', false)).toBe(
      'Enter a password, or untick Require a password.',
    )
    expect(passwordProblem('public', true, '', true)).toBeNull()
    expect(passwordProblem('public', true, ' short ', true)).toBe(
      'The password needs at least 8 characters.',
    )
    expect(passwordProblem('public', true, 'long enough', false)).toBeNull()
    expect(passwordProblem('everyone', true, '', false)).toBeNull()
  })

  it('refuses a person who is already listed', () => {
    const people = [{ email: 'Ann@x.test', name: 'Ann', level: 'read' }]
    expect(addPersonProblem(people, 'ann@x.test')).toBe(
      'ann@x.test already has access to this artifact.',
    )
  })
})
