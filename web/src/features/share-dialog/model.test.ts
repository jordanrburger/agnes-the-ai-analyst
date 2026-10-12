import { describe, expect, it } from 'vitest'
import { addGroup, applyAct, availableGroups, desiredGroupIds, newModel } from './model'

const GROUPS = [
  { id: 'everyone', name: 'Everyone (workspace)', is_everyone: true },
  { id: 'g_dp', name: 'Data Platform', is_everyone: false },
  { id: 'g_fin', name: 'Finance', is_everyone: false },
  { id: 'g_legal', name: 'Legal', is_everyone: false },
  { id: 'g_emea', name: 'EMEA RevOps', is_everyone: false },
]

describe('share dialog save body', () => {
  it('keeps pending groups, adds new ones, drops removed ones and never names locked groups', () => {
    const m = newModel(
      { resourceType: 'agent', resourceId: 'a1', approvalRequired: true },
      GROUPS,
      {
        group_ids: ['g_dp', 'g_mkt'],
        pending_group_ids: ['g_emea'],
        locked_groups: [{ group_id: 'g_mkt', name: 'Marketing' }],
      },
    )
    expect(desiredGroupIds(addGroup(applyAct(m, 'remove', 'g_dp'), 'g_fin'))).toEqual([
      'g_emea',
      'g_fin',
    ])
  })

  it('keeps an artifact group that holds only a Commenter or Editor level', () => {
    const m = newModel({ resourceType: 'artifact', resourceId: 'x1' }, GROUPS, {
      group_ids: ['g_fin'],
      levels: { g_legal: 'manage' },
    })
    expect(desiredGroupIds(addGroup(m, 'g_dp'))).toEqual(['g_fin', 'g_legal', 'g_dp'])
  })

  it('offers only groups not already listed, Everyone first', () => {
    const m = newModel({ resourceType: 'collection', resourceId: 'c1' }, GROUPS, {
      group_ids: ['g_fin'],
    })
    const offered = availableGroups(m, '').map((g) => g.id)
    expect(offered).not.toContain('g_fin')
    expect(offered[0]).toBe('everyone')
    const found = availableGroups(m, 'leg')
    expect(found.length).toBeGreaterThan(0)
    expect(found.every((g) => g.name.toLowerCase().includes('leg'))).toBe(true)
  })
})
