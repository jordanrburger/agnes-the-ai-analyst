import { afterEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { artifactDetailApi, type PageContext } from './api'
import {
  FOREIGN_END_REASON,
  SharingSaveFailure,
  audienceEndChanges,
  foreignEndLimit,
  grantChanges,
  readSharing,
  reconcileSharing,
  saveSharing,
  draftWithoutSkipped,
  endSummary,
  sharingCheckBody,
  sharingDirty,
  sharingDraft,
  sharingSummary,
} from './sharing'

afterEach(() => vi.unstubAllGlobals())

function server(visibility = 'instance', failGrants = false) {
  const artifact = { id: 'a', visibility, instance_audience: 'everyone', share_generation: 1 }
  const state = {
    resource_type: 'artifact',
    resource_id: 'a',
    visibility: 'shared',
    group_ids: ['everyone', 'finance'],
    levels: { finance: 'manage' },
    users: [],
  }
  const writes: { path: string; body: unknown }[] = []
  const groups: { id: string; name: string; is_everyone: boolean }[] = []
  const context = {
    level: 'owner',
    is_owner: true,
    public_links: true,
    shared_groups: [
      { id: 'everyone', name: 'Everyone', level: 'read', is_everyone: true },
      { id: 'finance', name: 'Finance', level: 'manage', is_everyone: false },
    ],
  } as PageContext
  vi.stubGlobal('fetch', async (input: Request) => {
    const path = new URL(input.url).pathname
    if (input.method !== 'GET') {
      const body = await input.json()
      writes.push({ path, body })
      if (failGrants && path === '/api/sharing/artifact/a')
        return Response.json({ detail: 'coverage refused' }, { status: 403 })
      if (path === '/api/artifacts/a' || path === '/api/artifacts/a/visibility')
        Object.assign(artifact, body)
      if (path === '/api/sharing/artifact/a') Object.assign(state, body)
      return Response.json({})
    }
    return Response.json(
      path.endsWith('page-context')
        ? context
        : path === '/api/sharing/groups'
          ? groups
          : path === '/api/sharing/artifact/a'
            ? state
            : artifact,
    )
  })
  return {
    client: artifactDetailApi(createApiClient('csrf', 'http://localhost')),
    artifact,
    state,
    writes,
    context,
    groups,
    recover: () => {
      failGrants = false
    },
  }
}

it('adds one person without changing audience or existing foreign and Everyone grants', async () => {
  const { client, writes } = server()
  const baseline = await readSharing(client, 'a')
  const draft = sharingDraft(baseline)
  draft.grants.push({
    key: 'person:p',
    kind: 'person',
    id: 'p',
    name: 'Person',
    email: 'p@example.test',
    level: 'read',
    isEveryone: false,
    locked: false,
    foreign: false,
    removed: false,
  })
  await saveSharing(client, baseline, draft)
  expect(writes).toEqual([
    {
      path: '/api/sharing/artifact/a',
      body: {
        group_ids: ['everyone', 'finance'],
        levels: { everyone: 'read', finance: 'manage' },
        remove_group_ids: [],
        users: [{ email: 'p@example.test', level: 'read' }],
        skip_uncovered: true,
        expected_share_generation: 1,
        confirm_broad_share: false,
      },
    },
  ])
  expect(sharingSummary({ ...draft, audience: 'private' })).toBe(
    'Everyone signed in to this instance (Everyone group still has access)',
  )
})

it.each(['public', 'instance'])(
  'stops at failed grants before widening and narrows first from %s',
  async (visibility) => {
    const { client, writes } = server(visibility, true)
    const baseline = await readSharing(client, 'a')
    const draft = sharingDraft(baseline)
    draft.audience = visibility === 'public' ? 'private' : 'public'
    draft.grants = draft.grants.map((g) => ({ ...g, removed: true }))
    await expect(saveSharing(client, baseline, draft)).rejects.toThrow()
    expect(writes.map((w) => w.path)).toEqual(
      visibility === 'public'
        ? ['/api/artifacts/a', '/api/artifacts/a/visibility', '/api/sharing/artifact/a']
        : ['/api/sharing/artifact/a'],
    )
  },
)

it('refuses stale grants before writing and retains unrelated concurrent changes during reconciliation', async () => {
  const { client, state, writes } = server()
  const baseline = await readSharing(client, 'a')
  const draft = sharingDraft(baseline)
  draft.audience = 'private'
  state.levels.finance = 'read'
  await expect(saveSharing(client, baseline, draft)).rejects.toThrow('changed elsewhere')
  expect(writes).toEqual([])
  const current = sharingDraft(await readSharing(client, 'a'))
  expect(
    reconcileSharing(sharingDraft(baseline), draft, current).grants.find((g) => g.id === 'finance')
      ?.level,
  ).toBe('read')
  draft.grants = draft.grants.map((g) => (g.id === 'finance' ? { ...g, level: 'contribute' } : g))
  expect(() => reconcileSharing(sharingDraft(baseline), draft, current)).toThrow(
    'changed elsewhere',
  )
})

it('widens to public with the password in the same request after grants succeed', async () => {
  const { client, writes } = server()
  const baseline = await readSharing(client, 'a')
  const draft = sharingDraft(baseline)
  draft.audience = 'public'
  draft.passwordMode = 'set'
  draft.password = 'test-secret'
  draft.grants = draft.grants.map((g) => (g.id === 'finance' ? { ...g, level: 'read' } : g))
  await saveSharing(client, baseline, draft)
  expect(writes.map((w) => w.path)).toEqual([
    '/api/sharing/artifact/a',
    '/api/artifacts/a/visibility',
  ])
  expect(writes[1]?.body).toEqual({ visibility: 'public', password: 'test-secret' })
})

it.each([false, true])(
  'applies the public-link policy before a stored instance audience (enabled=%s)',
  async (publicLinks) => {
    const { client } = server('public')
    const snapshot = await readSharing(client, 'a')
    snapshot.context.public_links = publicLinks
    snapshot.state.group_ids = []
    snapshot.state.levels = {}
    const draft = sharingDraft(snapshot)
    expect(draft.audience).toBe(publicLinks ? 'public' : 'private')
    expect(sharingSummary(draft)).toBe(
      publicLinks ? 'Anyone with the link' : 'Only the owner can open it',
    )
  },
)

it.each([true, false])(
  'retries a committed restriction without opening access early (public policy=%s)',
  async (publicLinks) => {
    const { client, artifact, state, context, writes, recover } = server('public', true)
    artifact.instance_audience = publicLinks ? 'shared' : 'everyone'
    state.group_ids = ['finance']
    context.public_links = publicLinks
    const baseline = await readSharing(client, 'a')
    const wanted = sharingDraft(baseline)
    wanted.audience = 'everyone'
    wanted.grants = wanted.grants.map((grant) => ({ ...grant, level: 'read' }))
    const failure = await saveSharing(client, baseline, wanted).catch((error: unknown) => error)
    expect(failure).toBeInstanceOf(SharingSaveFailure)
    const current = await readSharing(client, 'a')
    expect(sharingSummary(sharingDraft(current), undefined, { name: 'Ann', you: true })).toBe(
      'You and the listed people and groups',
    )
    expect(writes.map((write) => write.path)).toEqual([
      '/api/artifacts/a',
      '/api/artifacts/a/visibility',
      '/api/sharing/artifact/a',
    ])
    const retry = reconcileSharing(
      sharingDraft(baseline),
      wanted,
      sharingDraft(current),
      (failure as SharingSaveFailure).committedAudience,
    )
    recover()
    await saveSharing(client, current, retry)
    expect(writes.slice(3).map((write) => write.path)).toEqual([
      '/api/sharing/artifact/a',
      '/api/artifacts/a',
    ])
    expect(sharingSummary(sharingDraft(await readSharing(client, 'a')))).toBe(
      'Everyone signed in to this instance',
    )
  },
)

const FUTURE = '2099-01-01T00:00:00+01:00'

it('sends only the ends the person changed and null for a cleared one', async () => {
  const { client, state, writes } = server()
  Object.assign(state, {
    users: [
      { user_id: 'u1', email: 'u1@example.test', name: 'U One', level: 'read', ends_at: FUTURE },
      { user_id: 'u2', email: 'u2@example.test', name: 'U Two', level: 'read', ends_at: FUTURE },
    ],
    group_ends: { finance: { ends_at: FUTURE, ended: false } },
  })
  const baseline = await readSharing(client, 'a')
  const draft = sharingDraft(baseline)
  draft.grants = draft.grants.map((g) =>
    g.id === 'u1'
      ? { ...g, endsAt: null }
      : g.id === 'u2'
        ? { ...g, endsAt: '2099-02-01T00:00:00+01:00' }
        : g,
  )
  await saveSharing(client, baseline, draft)
  expect(writes).toHaveLength(1)
  const body = writes[0]?.body as { users: unknown[]; group_ends_at?: unknown }
  expect(body.users).toEqual([
    { email: 'u1@example.test', level: 'read', ends_at: null },
    { email: 'u2@example.test', level: 'read', ends_at: '2099-02-01T00:00:00+01:00' },
  ])
  expect(body.group_ends_at).toBeUndefined()
})

it('sends a changed group end by group id', async () => {
  const { client, state, writes, groups } = server()
  groups.push({ id: 'finance', name: 'Finance', is_everyone: false })
  Object.assign(state, { group_ends: { finance: { ends_at: FUTURE, ended: false } } })
  const baseline = await readSharing(client, 'a')
  const draft = sharingDraft(baseline)
  draft.grants = draft.grants.map((g) =>
    g.id === 'finance' ? { ...g, endsAt: '2099-03-01T00:00:00+01:00' } : g,
  )
  await saveSharing(client, baseline, draft)
  expect((writes[0]?.body as { group_ends_at?: unknown } | undefined)?.group_ends_at).toEqual({
    finance: '2099-03-01T00:00:00+01:00',
  })
})

it('sets the Everyone end through settings and the public link end with the visibility', async () => {
  const { client, writes } = server()
  const baseline = await readSharing(client, 'a')
  const everyone = sharingDraft(baseline)
  everyone.everyoneEndsAt = FUTURE
  await saveSharing(client, baseline, everyone)
  expect(writes.at(-1)).toEqual({ path: '/api/artifacts/a', body: { everyone_ends_at: FUTURE } })
  const next = await readSharing(client, 'a')
  const link = sharingDraft(next)
  link.audience = 'public'
  link.publicEndsAt = FUTURE
  await saveSharing(client, next, link)
  expect(writes.at(-1)).toEqual({
    path: '/api/artifacts/a/visibility',
    body: { visibility: 'public', ends_at: FUTURE },
  })
})

const PAST = '2000-01-01T00:00:00+01:00'

it.each([
  ['a future', FUTURE],
  ['an elapsed', PAST],
])('adds the Everyone audience before removing its grant under %s end', async (_, end) => {
  const { client, artifact, state, writes } = server('instance', true)
  Object.assign(artifact, { instance_audience: 'shared', everyone_ends_at: end })
  Object.assign(state, { group_ends: { everyone: { ends_at: end, ended: end === PAST } } })
  const baseline = await readSharing(client, 'a')
  const draft = sharingDraft(baseline)
  draft.audience = 'everyone'
  draft.grants = draft.grants.map((g) => (g.id === 'everyone' ? { ...g, removed: true } : g))
  const failure = await saveSharing(client, baseline, draft).catch((error: unknown) => error)
  expect(failure).toBeInstanceOf(SharingSaveFailure)
  expect(writes.map((w) => w.path)).toEqual(['/api/artifacts/a', '/api/sharing/artifact/a'])
  expect(writes[0]?.body).toEqual({ instance_audience: 'everyone' })
  const current = await readSharing(client, 'a')
  const retry = reconcileSharing(sharingDraft(baseline), draft, sharingDraft(current))
  expect(retry.everyoneEndsAt).toBe(end)
  expect(retry.audience).toBe('everyone')
})

it('removes the Everyone grant on retry without touching the end', async () => {
  const { client, artifact, state, writes, recover } = server('instance', true)
  Object.assign(artifact, { instance_audience: 'shared', everyone_ends_at: PAST })
  Object.assign(state, { group_ends: { everyone: { ends_at: PAST, ended: true } } })
  const baseline = await readSharing(client, 'a')
  const draft = sharingDraft(baseline)
  draft.audience = 'everyone'
  draft.grants = draft.grants.map((g) => (g.id === 'everyone' ? { ...g, removed: true } : g))
  await saveSharing(client, baseline, draft).catch(() => undefined)
  const current = await readSharing(client, 'a')
  recover()
  await saveSharing(
    client,
    current,
    reconcileSharing(sharingDraft(baseline), draft, sharingDraft(current)),
  )
  expect(writes.slice(2).map((w) => w.path)).toEqual(['/api/sharing/artifact/a'])
  expect(JSON.stringify(writes.slice(2))).not.toContain('ends_at')
})

it.each([
  ['a future', FUTURE],
  ['an elapsed', PAST],
])('adds the Everyone grant before dropping the audience under %s end', async (_, end) => {
  const { client, artifact, state, writes } = server()
  Object.assign(artifact, { instance_audience: 'everyone', everyone_ends_at: end })
  Object.assign(state, {
    group_ids: ['finance'],
    group_ends: { everyone: { ends_at: end, ended: end === PAST } },
  })
  const baseline = await readSharing(client, 'a')
  const draft = sharingDraft(baseline)
  draft.audience = 'private'
  draft.grants.push({
    key: 'group:everyone',
    kind: 'group',
    id: 'everyone',
    name: 'Everyone',
    level: 'read',
    isEveryone: true,
    locked: false,
    foreign: false,
    removed: false,
  })
  await saveSharing(client, baseline, draft)
  expect(writes.map((w) => w.path)).toEqual(['/api/sharing/artifact/a', '/api/artifacts/a'])
  expect(writes[1]?.body).toEqual({ instance_audience: 'shared' })
  expect(JSON.stringify(writes)).not.toContain('ends_at')
})

it('sends null when the Everyone audience end is cleared', async () => {
  const { client, artifact, state, writes } = server()
  Object.assign(artifact, { instance_audience: 'everyone', everyone_ends_at: FUTURE })
  Object.assign(state, { group_ends: { everyone: { ends_at: FUTURE, ended: false } } })
  const baseline = await readSharing(client, 'a')
  const draft = sharingDraft(baseline)
  draft.everyoneEndsAt = null
  await saveSharing(client, baseline, draft)
  expect(writes.at(-1)).toEqual({ path: '/api/artifacts/a', body: { everyone_ends_at: null } })
})

it('adopts an end another editor set while a save failed, and flags a divergent one', async () => {
  const { client } = server()
  const before = sharingDraft(await readSharing(client, 'a'))
  const wanted = { ...before, grants: [...before.grants] }
  const current = { ...before, publicEndsAt: FUTURE, everyoneEndsAt: FUTURE }
  const merged = reconcileSharing(before, wanted, current)
  expect(merged.publicEndsAt).toBe(FUTURE)
  expect(merged.everyoneEndsAt).toBe(FUTURE)
  const edited = { ...wanted, publicEndsAt: '2099-05-01T00:00:00+01:00' }
  expect(() => reconcileSharing(before, edited, current)).toThrow('access end date changed')
})

it.each(['shared', 'everyone'])(
  'turns the public link off when Everyone replaces the Everyone grant (stored audience %s)',
  async (stored) => {
    const { client, artifact, writes } = server('public')
    Object.assign(artifact, { instance_audience: stored })
    const baseline = await readSharing(client, 'a')
    const draft = sharingDraft(baseline)
    expect(draft.audience).toBe('public')
    draft.audience = 'everyone'
    draft.grants = draft.grants.map((g) => (g.id === 'everyone' ? { ...g, removed: true } : g))
    await saveSharing(client, baseline, draft)
    expect(artifact.visibility).toBe('instance')
    expect(artifact.instance_audience).toBe('everyone')
    const restricted = writes.findIndex((w) => w.path === '/api/artifacts/a/visibility')
    const removed = writes.findIndex((w) => w.path === '/api/sharing/artifact/a')
    expect(restricted).toBeGreaterThanOrEqual(0)
    expect(restricted).toBeLessThan(removed)
    expect(sharingSummary(sharingDraft(await readSharing(client, 'a')))).toBe(
      'Everyone signed in to this instance',
    )
  },
)

function foreignServer(end: string | null) {
  const setup = server()
  Object.assign(setup.state, {
    group_ids: ['everyone', 'finance', 'board'],
    levels: { finance: 'manage', board: 'read' },
    group_ends: end ? { board: { ends_at: end, ended: false } } : {},
  })
  return setup
}

it.each([
  ['a later end', '2099-07-01T00:00:00+02:00'],
  ['no end', null],
])('refuses %s on a group the owner cannot share with', async (_, wanted) => {
  const { client, writes } = foreignServer('2099-06-01T00:00:00+02:00')
  const baseline = await readSharing(client, 'a')
  const draft = sharingDraft(baseline)
  const board = draft.grants.find((g) => g.id === 'board')!
  expect(board.foreign).toBe(true)
  expect(foreignEndLimit(sharingDraft(baseline), board)).toBe('2099-06-01T00:00:00+02:00')
  draft.grants = draft.grants.map((g) => (g.id === 'board' ? { ...g, endsAt: wanted } : g))
  await expect(saveSharing(client, baseline, draft)).rejects.toThrow(FOREIGN_END_REASON)
  expect(writes).toEqual([])
})

it('sends an earlier end for a group the owner cannot share with', async () => {
  const { client, writes } = foreignServer('2099-06-01T00:00:00+02:00')
  const baseline = await readSharing(client, 'a')
  const draft = sharingDraft(baseline)
  draft.grants = draft.grants.map((g) =>
    g.id === 'board' ? { ...g, endsAt: '2099-05-01T00:00:00+02:00' } : g,
  )
  await saveSharing(client, baseline, draft)
  expect((writes[0]?.body as { group_ends_at?: unknown } | undefined)?.group_ends_at).toEqual({
    board: '2099-05-01T00:00:00+02:00',
  })
})

it('puts no limit on a foreign group without an end or on a group the owner can share with', async () => {
  const { client } = foreignServer(null)
  const saved = sharingDraft(await readSharing(client, 'a'))
  for (const grant of saved.grants) expect(foreignEndLimit(saved, grant)).toBeUndefined()
})

it('says in the preview that a cleared end leaves the access without an end date', async () => {
  const { client, state } = server()
  Object.assign(state, {
    users: [
      { user_id: 'u1', email: 'u1@example.test', name: 'U One', level: 'read', ends_at: FUTURE },
    ],
  })
  const saved = sharingDraft(await readSharing(client, 'a'))
  const draft = {
    ...saved,
    grants: saved.grants.map((g) => (g.id === 'u1' ? { ...g, endsAt: null } : g)),
  }
  expect(grantChanges(saved, draft)).toEqual(['U One: Reader · No end date'])
  expect(grantChanges(saved, saved)).toEqual([])
})

it('says in the preview when the public link or Everyone end is cleared or changed', async () => {
  const { client, artifact, state } = server('public')
  Object.assign(artifact, { public_link_ends_at: FUTURE, everyone_ends_at: FUTURE })
  Object.assign(state, { group_ids: ['finance'] })
  const saved = sharingDraft(await readSharing(client, 'a'))
  expect(audienceEndChanges(saved, saved)).toEqual([])
  expect(audienceEndChanges(saved, { ...saved, publicEndsAt: null })).toEqual([
    'Public link: No end date',
  ])
  const later = '2099-02-01T00:00:00+01:00'
  expect(audienceEndChanges(saved, { ...saved, publicEndsAt: later })).toEqual([
    `Public link: ${endSummary(later)}`,
  ])
  expect(
    audienceEndChanges(saved, { ...saved, audience: 'everyone', everyoneEndsAt: null }),
  ).toEqual(['Everyone: No end date'])
})

it('saves with the generation it read after its own link change and returns who was left out', async () => {
  const { client, state, writes } = server()
  Object.assign(state, { share_generation: 4 })
  const left = { user_id: 'p', disposition: 'skip', data: 'needs_data_approval' }
  vi.spyOn(client, 'updateSettings').mockImplementation(async () => {
    Object.assign(state, { share_generation: 5 })
    return {} as never
  })
  const put = vi.spyOn(client, 'setSharing').mockResolvedValue({ outcomes: [left] } as never)
  const baseline = await readSharing(client, 'a')
  const draft = sharingDraft(baseline)
  draft.audience = 'private'
  draft.grants.push({
    key: 'person:p',
    kind: 'person',
    id: 'p',
    name: 'Person',
    email: 'p@example.test',
    level: 'read',
    isEveryone: false,
    locked: false,
    foreign: false,
    removed: false,
  })
  const audienceOnly = { ...baseline, state: { ...baseline.state, group_ids: ['finance'] } }
  state.group_ids = ['finance']
  draft.grants = draft.grants.filter((g) => g.id !== 'everyone')
  const saved = await saveSharing(client, audienceOnly, draft)
  expect(put.mock.calls[0]?.[1]).toMatchObject({
    skip_uncovered: true,
    expected_share_generation: 5,
  })
  expect(saved.outcomes).toEqual([left])
  expect(writes).toEqual([])
})

it('keeps the stored role of a left-out person and drops a new one from the effective draft', async () => {
  const { client, state } = server()
  Object.assign(state, {
    users: [{ user_id: 'u1', email: 'u1@example.test', name: 'U One', level: 'read' }],
  })
  const saved = sharingDraft(await readSharing(client, 'a'))
  const draft = {
    ...saved,
    grants: [
      ...saved.grants.map((g) => (g.id === 'u1' ? { ...g, level: 'manage' as const } : g)),
      { ...saved.grants.find((g) => g.id === 'u1')!, key: 'person:u2', id: 'u2' },
    ],
  }
  const effective = draftWithoutSkipped(saved, draft, new Set(['u1', 'u2']))
  expect(sharingDirty(effective, saved)).toBe(false)
  expect(sharingCheckBody(saved, draft).users).toHaveLength(2)
  expect(sharingCheckBody(saved, saved)).toEqual({})
})

it.each(['group_ends', 'users', 'levels'])(
  'never adopts a newer generation over a concurrent change to %s',
  async (field) => {
    const { client, state } = server()
    Object.assign(state, {
      share_generation: 4,
      group_ends: { finance: { ends_at: FUTURE, ended: false } },
    })
    vi.spyOn(client, 'updateSettings').mockImplementation(async () => {
      Object.assign(state, {
        share_generation: 6,
        [field]: {
          group_ends: { finance: { ends_at: '2098-01-01T00:00:00+01:00', ended: false } },
          users: [{ user_id: 'z', email: 'z@example.test', name: 'Z', level: 'read' }],
          levels: { finance: 'read' },
        }[field],
      })
      return {} as never
    })
    const put = vi.spyOn(client, 'setSharing')
    const baseline = await readSharing(client, 'a')
    const draft = sharingDraft(baseline)
    draft.audience = 'private'
    draft.grants = draft.grants
      .map((g) => (g.id === 'finance' ? { ...g, level: 'contribute' as const } : g))
      .filter((g) => g.id !== 'everyone')
    await expect(saveSharing(client, baseline, draft)).rejects.toThrow(/Sharing changed/)
    expect(put).not.toHaveBeenCalled()
  },
)
