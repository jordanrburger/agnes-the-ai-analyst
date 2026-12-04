import { describe, expect, it } from 'vitest'
import {
  addPersonProblem,
  groupAudience,
  passwordProblem,
  reachChoices,
  reachOf,
  rulesSummary,
} from './access'

describe('reachOf', () => {
  it('reads the reach from visibility and the instance audience', () => {
    expect(reachOf({ id: 'a', content_kind: 'document', visibility: 'public' })).toBe('public')
    expect(reachOf({ id: 'a', content_kind: 'document', visibility: 'public' }, false)).toBe(
      'private',
    )
    expect(
      reachOf({
        id: 'a',
        content_kind: 'document',
        visibility: 'instance',
        instance_audience: 'everyone',
      }),
    ).toBe('everyone')
    expect(
      reachOf({
        id: 'a',
        content_kind: 'document',
        visibility: 'instance',
        instance_audience: 'shared',
      }),
    ).toBe('private')
  })

  it('leaves the public link out when the instance turns it off', () => {
    expect(reachChoices('Agnes', false).map((c) => c.value)).toEqual(['private', 'everyone'])
  })
})

describe('access validation', () => {
  it('needs a password for a public link that requires one', () => {
    expect(passwordProblem('public', true, '', false)).toBe(
      'Enter a password, or untick Require a password.',
    )
    expect(passwordProblem('public', true, '', true)).toBeNull()
    expect(passwordProblem('public', true, ' short ', true)).not.toBeNull()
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

describe('groupAudience', () => {
  it('names everyone, counts members, and stays quiet when the count is unknown', () => {
    expect(groupAudience({ is_everyone: true, members: null })).toBe('Everyone')
    expect(groupAudience({ members: 1 })).toBe('1 member')
    expect(groupAudience({ members: 12 })).toBe('12 members')
    expect(groupAudience({ members: null })).toBeNull()
  })
})

describe('rulesSummary', () => {
  const defaults = {
    comments_open: true,
    comments_visible: true,
    form_responses: false,
    live_cursors: true,
  }

  it('names only the rules that differ from a new artifact', () => {
    const standard = rulesSummary(defaults)
    expect(rulesSummary({ ...defaults, live_cursors: undefined })).toBe(standard)
    const changed = rulesSummary({ ...defaults, comments_visible: false, form_responses: true })
    expect(changed).not.toBe(standard)
    expect(changed.split(' · ')).toHaveLength(2)
    expect(
      rulesSummary({
        ...defaults,
        comments_open: false,
        comments_visible: false,
        live_cursors: false,
      }).split(' · '),
    ).toHaveLength(3)
  })
})
