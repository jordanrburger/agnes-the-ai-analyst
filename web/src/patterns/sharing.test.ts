import { describe, expect, it } from 'vitest'
import {
  SHARING_LABELS,
  SHARING_PENDING,
  SHARING_PENDING_HELP,
  levelOfReach,
  levelOfVisibility,
  sharingLabel,
  sharingTooltip,
} from './sharing'

describe('sharing vocabulary', () => {
  it('has four labels in order', () => {
    expect(SHARING_LABELS).toEqual(['Private', 'Groups', 'Everyone', 'Public link'])
  })

  it('names a share waiting for an admin one way', () => {
    expect(SHARING_PENDING).toBe('Waiting for approval')
    expect(SHARING_PENDING_HELP).toBe('An admin reviews it')
  })

  it('names the groups when known and counts them otherwise', () => {
    expect(sharingLabel('groups', { names: ['Finance', 'Sales'] })).toBe('Finance, Sales')
    expect(sharingLabel('groups', { names: ['Finance', 'Sales', 'Ops', 'HR'] })).toBe('Finance +3')
    expect(sharingLabel('groups', { count: 3 })).toBe('3 groups')
    expect(sharingLabel('groups')).toBe('Groups')
    expect(sharingLabel('public', { names: ['Finance'] })).toBe('Public link')
  })

  it('writes the tooltip per state with the instance name', () => {
    const ctx = { instanceName: 'Acme' }
    expect(sharingTooltip('private', ctx)).toBe('Only the owner can open it.')
    expect(sharingTooltip('everyone', ctx)).toBe('Everyone signed in to Acme.')
    expect(sharingTooltip('public', ctx)).toBe('Anyone with the link.')
    expect(sharingTooltip('groups', { ...ctx, groups: { names: ['Finance'] } })).toContain(
      'Finance',
    )
  })

  it('maps both API vocabularies onto the four states', () => {
    expect(['private', 'shared', 'workspace', 'public'].map(levelOfVisibility)).toEqual([
      'private',
      'groups',
      'everyone',
      'public',
    ])
    expect((['only_owner', 'selected', 'everyone', 'public'] as const).map(levelOfReach)).toEqual([
      'private',
      'groups',
      'everyone',
      'public',
    ])
  })
})
