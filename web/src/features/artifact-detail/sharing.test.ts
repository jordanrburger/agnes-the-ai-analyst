import { afterEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { artifactDetailApi, type PageContext } from './api'
import {
  SharingSaveFailure,
  readSharing,
  reconcileSharing,
  saveSharing,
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
          ? []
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
    expect(sharingSummary(sharingDraft(current))).toBe('You and the listed people and groups')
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
