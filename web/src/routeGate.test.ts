import { QueryClient, QueryObserver } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from './api/client'
import { forgetIdentity } from './api/identityChange'
import type { Bootstrap } from './bootstrap'
import { serverConfigApi, SETTINGS_QUERY_KEY } from './features/admin-server-config/api'
import { routeRecords } from '../gates/lib/pageRegistry'
import { clientGate, createGateMemory, ENTITY_CHECKS, OPEN } from './routeGate'

function boot(extra: Partial<Bootstrap> = {}, isAdmin = false): Bootstrap {
  return {
    user: { id: '1', email: 'u@example.com', name: 'U', is_admin: isAdmin },
    csrf_token: 'tok',
    instance: { name: 'Agnes', brand: 'Agnes' },
    route: '/',
    routes: [
      { path: '/admin/knowledge-digests', spa: true, guard: 'knowledge_digests' },
      { path: '/whats-new', spa: true, guard: 'agnes_features' },
      { path: '/wallet', spa: true, access: 'wallet' },
      { path: '/admin/improvement/items/{item_id}', spa: true, entity: 'memory_item' },
      { path: '/metric-catalog/$', spa: true, entity: 'metric' },
      { path: '/admin/server-config/{area}', spa: true, entity: 'server_config_area' },
      { path: '/agents', spa: true, redirect: 'agents_builder' },
      { path: '/library', spa: true, redirect: 'library_named' },
    ],
    flags: {
      guards: { knowledge_digests: false, agnes_features: false },
      not_found: ['agnes_features'],
      access: { wallet: false },
      off: {
        knowledge_digests: { name: 'Knowledge digests', what: 'Summaries.', setting_href: null },
        wallet: { name: 'Wallet', what: 'Budgets.', setting_href: null },
      },
    },
    ...extra,
  }
}

async function gate(bootstrap: Bootstrap, pathname: string, search = '') {
  const memory = createGateMemory()
  memory.firstLoad = false
  return clientGate(bootstrap, createApiClient('tok', 'http://localhost'), memory, pathname, search)
}

function answer(status: number, body: unknown = {}) {
  const fetch = vi.fn(async (_request: Request) => new Response(JSON.stringify(body), { status }))
  vi.stubGlobal('fetch', fetch)
  return fetch
}

afterEach(() => vi.unstubAllGlobals())

describe('clientGate', () => {
  it('gates the first load but leaves its redirects to the server', async () => {
    answer(404)
    const api = createApiClient('tok', 'http://localhost')
    expect(
      await clientGate(boot(), api, createGateMemory(), '/admin/improvement/items/x', ''),
    ).toEqual({ state: 'not_found' })
    expect(await clientGate(boot(), api, createGateMemory(), '/agents', '?new=1')).toEqual(OPEN)
  })

  it('maps a switched-off guard to the off page, the not-found state or home', async () => {
    expect((await gate(boot({}, true), '/admin/knowledge-digests')).state).toBe('off')
    expect(await gate(boot(), '/admin/knowledge-digests')).toEqual({ state: 'leave', href: '/' })
    expect(await gate(boot(), '/whats-new')).toEqual({ state: 'not_found' })
  })

  it('shows the wallet off page in place of a refused wallet check', async () => {
    expect((await gate(boot(), '/wallet')).state).toBe('off')
    const flags = { ...boot().flags!, off: {} }
    expect(await gate(boot({ flags }), '/wallet')).toEqual({ state: 'forbidden' })
  })

  it('refuses an admin route the user does not pass, asking only why', async () => {
    const error = {
      code: 403,
      title: 'You don’t have access to this',
      explain: 'Paused.',
      tone: 'locked',
      reason: { kind: 'admin_elevation_paused' },
      request_id: null,
      debug: null,
    }
    const fetch = answer(200, { error })
    const routes = [
      { path: '/admin/users/{user_id}', spa: true, entity: 'user', requires: 'admin' },
    ]
    const flags = { ...boot().flags!, requires: { admin: false } }
    expect(await gate(boot({ routes, flags }), '/admin/users/u1', '?tab=a')).toEqual({
      state: 'forbidden',
      error,
    })
    const asked = new URL(fetch.mock.calls[0]![0].url)
    expect([fetch.mock.calls.length, asked.pathname, asked.searchParams.get('path')]).toEqual([
      1,
      '/api/page-data/refusal',
      '/admin/users/u1?tab=a',
    ])
    const allowed = { ...flags, requires: { admin: true } }
    expect(await gate(boot({ routes, flags: allowed }), '/admin/users/u1')).toEqual(OPEN)
  })

  it('refuses a non-admin an admin route before its feature switch', async () => {
    answer(200, {})
    const routes = [
      {
        path: '/admin/knowledge-digests',
        spa: true,
        guard: 'knowledge_digests',
        requires: 'admin',
      },
    ]
    const refused = { ...boot().flags!, requires: { admin: false } }
    expect(await gate(boot({ routes, flags: refused }), '/admin/knowledge-digests')).toEqual({
      state: 'forbidden',
    })
    const allowed = { ...refused, requires: { admin: true } }
    expect(
      (await gate(boot({ routes, flags: allowed }, true), '/admin/knowledge-digests')).state,
    ).toBe('off')
  })

  it('maps the detail GET to not-found, forbidden or login', async () => {
    answer(404)
    expect(await gate(boot(), '/admin/improvement/items/x')).toEqual({ state: 'not_found' })
    answer(403)
    expect(await gate(boot(), '/admin/improvement/items/x')).toEqual({ state: 'forbidden' })
    answer(403)
    expect(await gate(boot(), '/metric-catalog/m1')).toEqual({ state: 'not_found' })
    answer(401)
    expect(await gate(boot(), '/admin/improvement/items/x', '?tab=a')).toEqual({
      state: 'leave',
      href: '/login?next=%2Fadmin%2Fimprovement%2Fitems%2Fx%3Ftab%3Da',
    })
  })

  it('finds a server-config area in the settings list', async () => {
    answer(200, { areas: [{ id: 'ai' }], settings: [], cards: [] })
    expect(await gate(boot(), '/admin/server-config/ai')).toEqual({ state: 'open' })
    answer(200, { areas: [{ id: 'ai' }], settings: [], cards: [] })
    expect(await gate(boot(), '/admin/server-config/nope')).toEqual({ state: 'not_found' })
  })

  it('shares the settings it fetched with the page instead of fetching them again', async () => {
    const fetch = answer(200, { areas: [{ id: 'ai' }], settings: [], cards: [] })
    const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: 5_000 } } })
    const memory = createGateMemory()
    const api = createApiClient('tok', 'http://localhost')
    expect(
      await clientGate(boot(), api, memory, '/admin/server-config/ai', '', queryClient),
    ).toEqual(OPEN)
    const page = new QueryObserver(queryClient, {
      queryKey: SETTINGS_QUERY_KEY,
      queryFn: serverConfigApi(api).settings,
    })
    const stop = page.subscribe(() => {})
    expect(page.getCurrentResult().data).toMatchObject({ areas: [{ id: 'ai' }] })
    expect(page.getCurrentResult().isFetching).toBe(false)
    stop()
    expect(fetch).toHaveBeenCalledTimes(1)
  })

  it('leaves the shared settings alone when they changed or the identity was forgotten mid-check', async () => {
    const queryClient = new QueryClient()
    let during = () => {}
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        during()
        return new Response(JSON.stringify({ areas: [{ id: 'ai' }], settings: [], cards: [] }))
      }),
    )
    const api = createApiClient('tok', 'http://localhost')
    const path = '/admin/server-config/ai'
    during = () => queryClient.setQueryData(SETTINGS_QUERY_KEY, { areas: [], fresher: true })
    await clientGate(boot(), api, createGateMemory(), path, '', queryClient)
    expect(queryClient.getQueryData(SETTINGS_QUERY_KEY)).toMatchObject({ fresher: true })
    queryClient.clear()
    during = () => forgetIdentity(queryClient)
    await clientGate(boot(), api, createGateMemory(), path, '', queryClient)
    expect(queryClient.getQueryData(SETTINGS_QUERY_KEY)).toBeUndefined()
  })

  it('asks the API on every check even with fresh shared settings, so a revoked admin is refused', async () => {
    let status = 200
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(JSON.stringify({ areas: [{ id: 'ai' }], settings: [], cards: [] }), {
            status,
          }),
      ),
    )
    const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: 5_000 } } })
    const api = createApiClient('tok', 'http://localhost')
    const path = '/admin/server-config/ai'
    expect(await clientGate(boot(), api, createGateMemory(), path, '', queryClient)).toEqual(OPEN)
    status = 403
    expect(await clientGate(boot(), api, createGateMemory(), path, '', queryClient)).toEqual({
      state: 'forbidden',
    })
  })

  it('sends an agents link that opens the builder to the builder', async () => {
    expect(await gate(boot(), '/agents', '?new=1')).toEqual({
      state: 'leave',
      href: '/agents/build?new=1',
    })
    expect(await gate(boot(), '/agents', '?view=mine')).toEqual({ state: 'open' })
  })
})

describe('ENTITY_CHECKS', () => {
  it('has a client check for every entity a served route names', () => {
    const missing = routeRecords()
      .filter((r) => r.spa && typeof r.entity === 'string' && !(r.entity in ENTITY_CHECKS))
      .map((r) => `${r.path}: ${r.entity}`)
    expect(missing).toEqual([])
  })
})

describe('the library redirect', () => {
  const switches = (named: boolean, plugins: boolean) =>
    boot({
      switches: {
        plugins_destination: plugins,
        agents_inbox_next: false,
        named_browse_destinations: named,
      },
    })

  it('hands the server only a query its redirect acts on, per switch', async () => {
    const leaves = async (b: Bootstrap, search: string) =>
      (await gate(b, '/library', search)).state === 'leave'
    expect(await leaves(switches(false, false), '?section=agent')).toBe(true)
    expect(await leaves(switches(false, false), '?view=apps')).toBe(false)
    expect(await leaves(switches(false, true), '?view=apps')).toBe(true)
    expect(await leaves(switches(true, true), '?view=apps')).toBe(false)
    expect(await leaves(switches(true, false), '?view=connections')).toBe(true)
    expect(await leaves(switches(false, true), '?view=connections')).toBe(true)
    expect(await leaves(switches(false, false), '?view=connections')).toBe(false)
    expect(await leaves(switches(true, false), '?q=sales')).toBe(false)
  })
})
