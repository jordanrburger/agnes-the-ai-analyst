import { describe, expect, it } from 'vitest'
import { statusMessage } from '../../api/errorMessages'
import {
  addGroup,
  addPerson,
  applyAct,
  audienceCount,
  availableGroups,
  buildRows,
  changeSummary,
  clearedDeclines,
  desiredGroupIds,
  groupEndsBody,
  needsSharingSave,
  newModel,
  peopleBody,
  removePerson,
  savedAudience,
  savedToast,
  setGroupEnds,
  setPersonEnds,
  setPersonLevel,
  sharingSaveError,
  withArrivals,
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

describe('direct people in the artifact dialog', () => {
  const PEOPLE = {
    group_ids: [],
    users: [{ user_id: 'u1', email: 'ana@x.io', name: 'Ana', level: 'contribute' }],
  }
  const own = (editPeople: boolean) =>
    newModel({ resourceType: 'artifact', resourceId: 'x1', editPeople }, GROUPS, PEOPLE)

  it('counts them beside Who can see it', () => {
    expect(audienceCount(own(true))).toBe('1 person')
    expect(audienceCount(removePerson(own(true), 'u1'))).toBe('')
  })

  it('lists them once, as editable people, when the dialog edits people', () => {
    expect(buildRows(own(true)).some((r) => r.id === 'user:u1')).toBe(false)
    expect(own(true).people).toEqual([
      { id: 'u1', email: 'ana@x.io', name: 'Ana', level: 'contribute', endsAt: null },
    ])
  })

  it('keeps the locked row where the dialog cannot edit people', () => {
    expect(buildRows(own(false)).find((r) => r.id === 'user:u1')).toMatchObject({
      kind: 'locked',
      name: 'Ana',
    })
  })

  it('counts adds, role changes and removals as unsaved changes', () => {
    const m = own(true)
    expect(changeSummary(m).dirty).toBe(false)
    const added = addPerson(m, { id: 'u2', email: 'bo@x.io', name: 'Bo', level: 'read' })
    expect(changeSummary(added)).toMatchObject({ dirty: true, text: 'Saving adds 1 person.' })
    expect(needsSharingSave(added)).toBe(true)
    const changed = setPersonLevel(m, 'u1', 'manage')
    expect(changeSummary(changed).text).toBe('Saving changes the role of 1 person.')
    const removed = removePerson(m, 'u1')
    expect(changeSummary(removed).text).toBe('Saving removes 1 person. Only you will see it.')
    expect(changeSummary(setPersonLevel(changed, 'u1', 'contribute')).dirty).toBe(false)
  })

  it('sends every kept person with their role', () => {
    const m = setPersonLevel(
      addPerson(own(true), { id: 'u2', email: 'bo@x.io', name: 'Bo', level: 'read' }),
      'u2',
      'contribute',
    )
    expect(peopleBody(m)).toEqual([
      { email: 'ana@x.io', level: 'contribute' },
      { email: 'bo@x.io', level: 'contribute' },
    ])
    expect(peopleBody(own(true))).toBeNull()
  })
})

describe('sharing save refusal', () => {
  it.each([true, false])('sends an expired session to sign in again (agent=%s)', (agent) => {
    expect(sharingSaveError(401, undefined, agent)).toBe(statusMessage(401))
    expect(sharingSaveError(500, undefined, agent)).not.toBe(statusMessage(401))
  })
})

describe('access end dates in the artifact dialog', () => {
  const END = '2099-02-01T00:00:00+01:00'
  const STATE = {
    group_ids: ['g_fin', 'everyone'],
    users: [{ user_id: 'u1', email: 'ana@x.io', name: 'Ana', level: 'read', ends_at: END }],
    group_ends: { g_fin: { ends_at: END, ended: false } },
  }
  const open = () =>
    newModel({ resourceType: 'artifact', resourceId: 'x1', editPeople: true }, GROUPS, STATE)

  it('starts clean with the stored ends', () => {
    const m = open()
    expect(m.people[0]?.endsAt).toBe(END)
    expect(groupEndsBody(m)).toBeNull()
    expect(needsSharingSave(m)).toBe(false)
  })

  it('takes in people granted while the dialog is open without marking a change', () => {
    const later = {
      ...STATE,
      users: [
        ...STATE.users,
        { user_id: 'u3', email: 'olga@x.io', name: 'Olga', level: 'contribute', ends_at: null },
      ],
    }
    const m = withArrivals(open(), later)
    expect(m.people.map((p) => p.name)).toEqual(['Ana', 'Olga'])
    expect(needsSharingSave(m)).toBe(false)
    const removed = removePerson(open(), 'u1')
    expect(withArrivals(removed, STATE)).toEqual(removed)
  })

  it('refreshes the role and end of a person nobody touched here', () => {
    const later = {
      ...STATE,
      users: [{ user_id: 'u1', email: 'ana@x.io', name: 'Ana', level: 'manage', ends_at: null }],
    }
    const m = withArrivals(open(), later)
    expect(m.people[0]).toMatchObject({ level: 'manage', endsAt: null })
    expect(m.peopleAtOpen[0]).toMatchObject({ level: 'manage', endsAt: null })
    expect(needsSharingSave(m)).toBe(false)
    expect(peopleBody(setPersonLevel(m, 'u1', 'read'))).toEqual([
      { email: 'ana@x.io', level: 'read' },
    ])
  })

  it("keeps the person's local edits when the stored access changes", () => {
    const later = {
      ...STATE,
      users: [{ user_id: 'u1', email: 'ana@x.io', name: 'Ana', level: 'manage', ends_at: null }],
    }
    const edited = setPersonLevel(open(), 'u1', 'contribute')
    const m = withArrivals(edited, later)
    expect(m.people[0]?.level).toBe('contribute')
    expect(m.peopleAtOpen[0]?.level).toBe('manage')
    const ended = setPersonEnds(open(), 'u1', null)
    expect(withArrivals(ended, STATE)).toEqual(ended)
  })

  it('keeps what this dialog still wants when someone else changed the sharing', () => {
    const mine = addPerson(
      addPerson(addGroup(removePerson(open(), 'u1'), 'g_ops'), {
        id: 'u2',
        email: 'bo@example.test',
        name: 'Bo',
        level: 'manage',
      }),
      { id: 'u4', email: 'ed@example.test', name: 'Ed', level: 'read' },
    )
    const m = withArrivals(mine, {
      group_ids: ['everyone'],
      users: [
        ...STATE.users,
        { user_id: 'u2', email: 'bo@example.test', name: 'Bo', level: 'read', ends_at: null },
        { user_id: 'u3', email: 'cy@example.test', name: 'Cy', level: 'contribute', ends_at: null },
      ],
      group_ends: {},
      share_generation: 7,
    })
    expect(m.people.map((p) => [p.name, p.level])).toEqual([
      ['Bo', 'manage'],
      ['Ed', 'read'],
      ['Cy', 'contribute'],
    ])
    expect(m.granted).toEqual(['everyone'])
    expect(desiredGroupIds(m)).toEqual(['everyone', 'g_ops'])
    expect(m.generation).toBe(7)
    const stale = withArrivals(m, { ...STATE, share_generation: 6 })
    expect(stale).toBe(m)
  })

  it('sends only the group ends that changed, Everyone under its literal key', () => {
    const m = setGroupEnds(setGroupEnds(open(), 'g_fin', null), 'everyone', END)
    expect(groupEndsBody(m)).toEqual({ g_fin: null, everyone: END })
    expect(needsSharingSave(m)).toBe(true)
    expect(changeSummary(m).text).toContain('changes 2 access end dates')
  })

  it("sends a person's end only when it changed", () => {
    const m = setPersonEnds(open(), 'u1', null)
    expect(peopleBody(m)).toEqual([{ email: 'ana@x.io', level: 'read', ends_at: null }])
    const added = addPerson(open(), { id: 'u2', email: 'bo@x.io', name: 'Bo', level: 'read' })
    expect(peopleBody(added)).toEqual([
      { email: 'ana@x.io', level: 'read' },
      { email: 'bo@x.io', level: 'read' },
    ])
  })

  it('never sends ends for other resource types', () => {
    const m = newModel({ resourceType: 'data_app', resourceId: 'd1' }, GROUPS, STATE)
    expect(groupEndsBody(setGroupEnds(m, 'g_fin', null))).toBeNull()
  })

  it("keeps a person's stored end when they are removed and added back", () => {
    const back = addPerson(removePerson(open(), 'u1'), {
      id: 'u1',
      email: 'ana@x.io',
      name: 'Ana',
      level: 'read',
    })
    expect(back.people[0]?.endsAt).toBe(END)
    expect(needsSharingSave(back)).toBe(false)
  })

  it('names the end-date problem instead of asking to try again', () => {
    expect(sharingSaveError(422, { error: 'access_end_in_past' }, false)).toBe(
      'Pick a date that is still ahead.',
    )
    expect(sharingSaveError(403, { error: 'group_not_shareable' }, false)).toContain(
      'groups you are in',
    )
  })
})

describe('saved audience for Copy link', () => {
  const open = (resourceType: string, state: Parameters<typeof newModel>[2]) =>
    newModel({ resourceType, resourceId: 'r1' }, GROUPS, state)
  const reach = { instanceName: 'Agnes', publicLinks: true, password: false }
  const PAST = '2026-01-01T00:00:00Z'

  it('describes the saved audience, never the draft', () => {
    const m = open('artifact', { group_ids: ['g_fin'], users: [{ user_id: 'u1', name: 'Ann' }] })
    const draft = applyAct(addGroup(m, 'g_legal'), 'remove', 'g_fin')
    expect(savedAudience(draft, reach)).toBe(savedAudience(m, reach))
  })

  it('leaves out grants whose access has ended', () => {
    const only = open('artifact', { group_ids: ['g_fin'] })
    const ended = open('artifact', {
      group_ids: ['g_fin', 'g_legal', 'everyone'],
      users: [{ user_id: 'u1', name: 'Ann', ends_at: PAST }],
      group_ends: { g_legal: { ends_at: PAST }, everyone: { ends_at: PAST } },
    })
    expect(savedAudience(ended, reach)).toBe(savedAudience(only, reach))
  })

  it('counts a data app collaborator as someone who can open the link', () => {
    const app = open('data_app', {})
    const withEditors = savedAudience(app, {
      ...reach,
      collaborators: { people: 0, groups: [{ id: 'g_ops', name: 'Ops' }] },
    })
    expect(withEditors).toContain('Ops')
    expect(savedAudience(app, { ...reach, collaborators: null })).not.toBe(
      savedAudience(app, { ...reach, collaborators: { people: 0, groups: [] } }),
    )
  })

  it('counts groups by id, so a namesake counts and a group with two levels does not', () => {
    const app = open('data_app', { group_ids: ['g_fin', 'g_legal'] })
    const namesakes = (groups: { id: string; name: string }[]) =>
      savedAudience(app, { ...reach, collaborators: { people: 0, groups } })
    const sales = { id: 'g_sales', name: 'Sales' }
    expect(namesakes([sales, { id: 'g_fin', name: 'Finance' }])).toBe(namesakes([sales]))
    expect(namesakes([sales, { id: 'g_fin_synced', name: 'Finance' }])).not.toBe(namesakes([sales]))
  })

  it('names the owner unless the viewer is the owner', () => {
    const m = open('artifact', { group_ids: ['g_fin'] })
    const asOwner = savedAudience(m, { ...reach, owner: { name: 'Alice', you: true } })
    const asEditor = savedAudience(m, { ...reach, owner: { name: 'Alice', you: false } })
    expect(asOwner).not.toContain('Alice')
    expect(asEditor).toContain('Alice')
    expect(asEditor).not.toContain('You')
    const solo = open('artifact', {})
    expect(savedAudience(solo, { ...reach, owner: { name: 'Alice', you: false } })).toContain(
      'Alice',
    )
    expect(savedAudience(solo, { ...reach, owner: { name: 'Alice', you: true } })).not.toContain(
      'Alice',
    )
  })

  it('names what a public link really needs on this instance', () => {
    const link = open('artifact', { audience: 'public_link', group_ids: ['g_fin'] })
    const grantsOnly = open('artifact', { group_ids: ['g_fin'] })
    expect(savedAudience(link, { ...reach, password: true })).not.toBe(savedAudience(link, reach))
    expect(savedAudience(link, { ...reach, publicLinks: false })).toBe(
      savedAudience(grantsOnly, reach),
    )
  })
})
