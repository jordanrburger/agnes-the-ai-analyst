import { describe, expect, it } from 'vitest'
import { artifactAccessLabel, artifactAccessTooltip } from './bar'

describe('artifact access label', () => {
  it('never falls back to a bare Groups label', () => {
    expect(artifactAccessLabel('groups', [], 0)).toBe('People and groups')
    expect(artifactAccessLabel('groups', [], null)).toBe('People and groups')
  })

  it('names groups, counts people, and never stacks two counts', () => {
    expect(artifactAccessLabel('groups', ['Finance', 'Sales'], 0)).toBe('Finance, Sales')
    expect(artifactAccessLabel('groups', [], 1)).toBe('1 person')
    expect(artifactAccessLabel('groups', [], 3)).toBe('3 people')
    expect(artifactAccessLabel('groups', ['Finance'], 3)).toBe('Finance +3 people')
    expect(artifactAccessLabel('groups', ['Finance', 'Sales', 'Ops'], 3)).toBe('3 groups, 3 people')
    expect(artifactAccessLabel('groups', ['Finance'], null)).toBe('Finance')
  })

  it('keeps the shared wording for the other levels', () => {
    expect(artifactAccessLabel('private', [], 0)).toBe('Private')
    expect(artifactAccessLabel('everyone', [], 0)).toBe('Everyone')
  })
})

describe('artifact access tooltip', () => {
  it('tells a manager exactly who can open it', () => {
    expect(artifactAccessTooltip('groups', ['Finance'], 3, 'Agnes')).toBe(
      'Only members of Finance and 3 other people can open it.',
    )
    expect(artifactAccessTooltip('groups', ['Finance', 'Sales', 'Ops'], 1, 'Agnes')).toBe(
      'Only members of Finance, Sales and Ops, plus 1 other person, can open it.',
    )
    expect(artifactAccessTooltip('groups', [], 2, 'Agnes')).toBe('Shared with 2 people.')
  })

  it('does not claim "only" to a reader who cannot see the people', () => {
    expect(artifactAccessTooltip('groups', ['Finance'], null, 'Agnes')).toBe(
      'Members of Finance and anyone else it’s shared with can open it.',
    )
    expect(artifactAccessTooltip('groups', [], null, 'Agnes')).toBe(
      'Only the people and groups it is shared with can open it.',
    )
  })
})
