import { describe, expect, it } from 'vitest'
import {
  addPerson,
  peopleChanged,
  peopleOf,
  reachChoices,
  reachOf,
  reachWrites,
} from './artifactReach'

describe('artifact access', () => {
  it('reads who can open the link from the sharing state', () => {
    expect(reachOf({ audience: 'public_link' })).toBe('public')
    expect(reachOf({ audience: 'everyone' })).toBe('everyone')
    expect(reachOf({ audience: null })).toBe('groups')
  })

  it('writes the audience, and the visibility only across the public line', () => {
    expect(reachWrites('groups', 'everyone')).toEqual([
      { method: 'PATCH', path: 'audience', body: { instance_audience: 'everyone' } },
    ])
    expect(reachWrites('everyone', 'public')).toEqual([
      { method: 'PUT', path: 'visibility', body: { visibility: 'public' } },
    ])
    expect(reachWrites('public', 'groups').map((w) => w.path)).toEqual(['audience', 'visibility'])
    expect(reachWrites('public', 'public')).toEqual([])
  })

  it('offers Anyone with the link only where public links are on', () => {
    expect(reachChoices('Agnes', false).map((c) => c.value)).toEqual(['groups', 'everyone'])
    expect(reachChoices('Agnes', true).map((c) => c.value)).toContain('public')
  })

  it('tracks people added, removed and re-levelled', () => {
    const before = peopleOf({
      users: [{ user_id: 'u1', email: 'a@x', name: 'Ann', level: 'read' }],
    })
    expect(peopleChanged(before, before)).toBe(false)
    const added = addPerson(before, { user_id: 'u2', email: 'b@x' })
    expect(added.at(-1)).toEqual({ id: 'u2', email: 'b@x', name: 'b@x', level: 'read' })
    expect(addPerson(added, { user_id: 'u2', email: 'b@x' })).toBe(added)
    expect(peopleChanged(before, added)).toBe(true)
    expect(peopleChanged(before, [{ ...before[0]!, level: 'manage' }])).toBe(true)
  })
})
