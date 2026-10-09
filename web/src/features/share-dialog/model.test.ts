import { describe, expect, it } from 'vitest'
import {
  addGroup,
  applyAct,
  availableGroups,
  buildRows,
  changeSummary,
  desiredGroupIds,
  newModel,
  type OpenRequest,
  type ShareState,
} from './model'

const GROUPS = [
  { id: 'everyone', name: 'Everyone (workspace)', is_everyone: true },
  { id: 'g_dp', name: 'Data Platform', is_everyone: false },
  { id: 'g_fin', name: 'Finance', is_everyone: false },
  { id: 'g_legal', name: 'Legal', is_everyone: false },
  { id: 'g_po', name: 'People Ops', is_everyone: false },
  { id: 'g_emea', name: 'EMEA RevOps', is_everyone: false },
]

const AGENT: OpenRequest = { resourceType: 'agent', resourceId: 'a1', approvalRequired: true }

const AGENT_STATE: ShareState = {
  group_ids: ['g_dp', 'g_mkt'],
  pending_group_ids: ['g_emea'],
  declined: [
    { group_id: 'g_po', group_name: 'People Ops', decided_by_name: 'Admin', note: 'Too broad.' },
  ],
  locked_groups: [{ group_id: 'g_mkt', name: 'Marketing' }],
}

const model = (state: ShareState = AGENT_STATE, opts: OpenRequest = AGENT) =>
  newModel(opts, GROUPS, state)

describe('share dialog model', () => {
  it('lists only groups with a state, newest intent first', () => {
    const m = addGroup(model(), 'g_fin')
    expect(buildRows(m).map((r) => [r.name, r.status, r.actions.map((a) => a.label)])).toEqual([
      ['Finance', 'Will ask', ['Remove']],
      ['EMEA RevOps', 'Waiting for approval', ['Withdraw']],
      ['People Ops', 'Declined', ['Ask again', 'Dismiss']],
      ['Data Platform', 'Can use', ['Remove']],
      ['Marketing', 'Can use', []],
    ])
  })

  it('never names locked groups in the PUT', () => {
    expect(desiredGroupIds(model())).toEqual(['g_dp', 'g_emea'])
  })

  it('keeps the reason in view when asking again, and Undo restores the decline', () => {
    const asked = applyAct(model(), 'ask', 'g_po')
    const row = buildRows(asked)[0]!
    expect([row.status, row.quote, row.actions[0]?.label]).toEqual([
      'Will ask again',
      'Too broad.',
      'Undo',
    ])
    const back = applyAct(asked, 'undo-add', 'g_po')
    expect(buildRows(back).find((r) => r.id === 'g_po')?.status).toBe('Declined')
  })

  it('says what Save will do and labels the button from the same counts', () => {
    let m = model()
    expect(changeSummary(m)).toEqual({ text: 'No changes yet.', dirty: false, saveLabel: 'Save' })
    m = addGroup(m, 'g_fin')
    expect(changeSummary(m).saveLabel).toBe('Send request')
    m = applyAct(applyAct(addGroup(m, 'g_legal'), 'remove', 'g_dp'), 'remove', 'g_emea')
    expect(changeSummary(m).text).toMatch(
      /^Saving asks an admin about 2 groups, removes 1 group and withdraws 1 request\./,
    )
    expect(changeSummary(m).saveLabel).toBe('Send 2 requests')
  })

  it('names Everyone instead of counting it as a group', () => {
    const m = addGroup(addGroup(model(), 'everyone'), 'g_fin')
    expect(changeSummary(m).text).toMatch(/^Saving asks an admin about Everyone and 1 group\./)
  })

  it('gives Library items access without approval and says when it goes private', () => {
    const lib = (state: ShareState) =>
      model(state, { resourceType: 'collection', resourceId: 'c1' })
    const m = lib({ group_ids: ['g_fin'] })
    expect(changeSummary(applyAct(m, 'remove', 'g_fin')).text).toBe(
      'Saving removes 1 group. Only you will see it.',
    )
    expect(changeSummary(addGroup(m, 'g_legal')).text).toBe('Saving gives 1 group access.')
    expect(buildRows(addGroup(m, 'g_legal')).map((r) => r.status)).toEqual([
      'Will get access',
      'Can see',
    ])
  })

  it('never claims "only you" while someone else can still see it', () => {
    const m = model(
      {
        group_ids: ['g_fin'],
        locked_groups: [{ group_id: 'g_x', name: 'Partners' }],
        audience: 'everyone',
      },
      { resourceType: 'artifact', resourceId: 'x1' },
    )
    const removed = applyAct(m, 'remove', 'g_fin')
    expect(buildRows(removed).map((r) => [r.name, r.status])).toEqual([
      ['Finance', 'Will lose access'],
      ['Everyone in the organization', 'Can see'],
      ['Partners', 'Can see'],
    ])
    expect(changeSummary(removed).text).toBe('Saving removes 1 group.')
  })

  it('offers Ask again only for shareable groups, and never next to a grant', () => {
    const m = model({
      group_ids: ['g_fin'],
      declined: [
        { group_id: 'g_left', group_name: 'Old team' },
        { group_id: 'g_fin', group_name: 'Finance' },
      ],
    })
    expect(
      buildRows(m)
        .filter((r) => r.kind === 'declined')
        .map((r) => [r.name, r.actions.map((a) => a.label)]),
    ).toEqual([['Old team', ['Dismiss']]])
  })

  it('counts artifact level changes and keeps levels on rows', () => {
    const m = model(
      { group_ids: ['g_fin'], levels: {} },
      { resourceType: 'artifact', resourceId: 'x1' },
    )
    expect(buildRows(m)[0]?.level).toBe('read')
    const changed = { ...m, levels: { g_fin: 'manage' } }
    expect(buildRows(changed)[0]?.level).toBe('manage')
    expect(changeSummary(changed).text).toBe('Saving changes access for 1 group.')
  })

  it('searches unlisted groups, Everyone first', () => {
    const m = model()
    expect(availableGroups(m, '').map((g) => g.id)).toEqual(['everyone', 'g_fin', 'g_legal'])
    expect(availableGroups(m, 'leg').map((g) => g.id)).toEqual(['g_legal'])
  })
})
