import { describe, expect, it } from 'vitest'
import {
  addGroup,
  applyAct,
  audienceCount,
  availableGroups,
  buildRows,
  changeSummary,
  clearedDeclines,
  desiredGroupIds,
  needsSharingSave,
  newModel,
  savedToast,
} from './model'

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

describe('clearing a decline with Got it', () => {
  const declined = () =>
    newModel({ resourceType: 'agent', resourceId: 'a1', approvalRequired: true }, GROUPS, {
      group_ids: ['g_dp'],
      declined: [{ group_id: 'g_fin', group_name: 'Finance', note: 'Not yet.' }],
    })

  it('stages it until save and can be undone', () => {
    const m = applyAct(declined(), 'dismiss', 'g_fin')
    const row = buildRows(m).find((r) => r.id === 'g_fin')
    expect(row).toMatchObject({
      status: 'Will be cleared',
      removing: true,
      actions: [{ act: 'undo-dismiss', label: 'Undo' }],
    })
    expect(clearedDeclines(m)).toEqual(['g_fin'])
    expect(changeSummary(m)).toMatchObject({ dirty: true, text: 'Saving clears 1 decline.' })
    expect(needsSharingSave(m)).toBe(false)
    const undone = applyAct(m, 'undo-dismiss', 'g_fin')
    expect(buildRows(undone).find((r) => r.id === 'g_fin')?.status).toBe('Declined')
    expect(changeSummary(undone)).toMatchObject({ dirty: false, text: 'No changes yet.' })
  })

  it('counts it next to other changes, which still need a sharing save', () => {
    const m = applyAct(applyAct(declined(), 'dismiss', 'g_fin'), 'remove', 'g_dp')
    expect(changeSummary(m).text).toBe(
      'Saving removes 1 group and clears 1 decline. Only you will be able to use it.',
    )
    expect(needsSharingSave(m)).toBe(true)
    expect(desiredGroupIds(m)).toEqual([])
  })
})

describe('a share waiting for an admin', () => {
  it('reads Waiting for approval on the row and in the toast', () => {
    const opts = { resourceType: 'collection' as const, resourceId: 'c1', approvalRequired: true }
    const m = newModel(opts, GROUPS, { group_ids: [], pending_group_ids: ['g_emea'] })
    const pending = buildRows(m).find((r) => r.id === 'g_emea')
    expect(pending?.status).toBe('Waiting for approval')
    expect(pending?.meta).toBe('An admin reviews it')
    expect(savedToast(opts, true, {}, ['g_emea'], [], [], (id) => id)).toBe(
      'Share requested. Waiting for approval.',
    )
  })
})

describe('the count beside Who can use it', () => {
  const template = { resourceType: 'store_entity', resourceId: 't1', approvalRequired: true }

  it('words Everyone apart from the groups', () => {
    const m = newModel(template, GROUPS, {
      group_ids: ['g_fin'],
      pending_group_ids: ['everyone', 'g_legal'],
    })
    expect(audienceCount(m)).toBe('1 group · Everyone and 1 group waiting for approval')
  })

  it('counts plain groups as before', () => {
    const m = newModel(template, GROUPS, { group_ids: ['g_fin', 'g_dp'], pending_group_ids: [] })
    expect(audienceCount(m)).toBe('2 groups')
  })

  it('says Everyone alone when only Everyone has it', () => {
    const m = newModel(template, GROUPS, { group_ids: ['everyone'] })
    expect(audienceCount(m)).toBe('Everyone')
  })

  it('says nothing when nobody has it', () => {
    expect(audienceCount(newModel(template, GROUPS, { group_ids: [] }))).toBe('')
  })
})
