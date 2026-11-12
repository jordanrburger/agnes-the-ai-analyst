import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PATH = '/admin/users'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; search: string; body: unknown }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  window.localStorage.clear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const text = await req.clone().text()
    calls.push({
      method: req.method,
      path: url.pathname,
      search: url.search,
      body: text ? JSON.parse(text) : null,
    })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const ADA = {
  id: 'u1',
  email: 'ada@example.com',
  name: 'Ada Lovelace',
  role: 'analyst',
  is_admin: false,
  is_sso_user: false,
  groups: [],
  active: true,
  created_at: '2026-01-01T00:00:00Z',
  data_package_count: 1,
  last_pull_at: null,
}
const BOB = { ...ADA, id: 'u2', email: 'bob@example.com', name: 'Bob Builder' }
const SALES = {
  id: 'g1',
  name: 'Sales',
  description: null,
  member_count: 2,
  grant_count: 3,
  is_google_managed: false,
  is_system: false,
  origin: 'custom',
}

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/users', () => json([ADA, BOB]))
  handlers.set('GET /api/users/summary', () =>
    json({ total: 2, allowed_domains: [], google_synced_group_count: 0 }),
  )
  handlers.set('GET /api/admin/groups', () => json([SALES]))
  handlers.set('GET /api/admin/service-accounts', () => json([]))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PATH,
    routes: [{ path: PATH, spa: true, section_tabs: [] }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PATH] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('AdminUsersPage', () => {
  it('refetches the people list with the search term', async () => {
    mount()
    await screen.findByText('Ada Lovelace')
    await userEvent.type(screen.getByLabelText('Search people'), 'bob')
    await waitFor(() =>
      expect(
        calls.some(
          (c) => c.method === 'GET' && c.path === '/api/users' && c.search.includes('search=bob'),
        ),
      ).toBe(true),
    )
  })

  it('creates the account, then adds each picked group', async () => {
    mount({
      'POST /api/users': () => json({ ...ADA, id: 'u9', email: 'new@example.com' }, 201),
      'POST /api/admin/users/u9/memberships': () => json({}, 201),
    })
    await screen.findByText('Ada Lovelace')
    await userEvent.click(screen.getByRole('button', { name: '+ Invite person' }))
    await userEvent.type(await screen.findByLabelText('Email'), 'new@example.com')
    await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Join Sales' }))
    await userEvent.click(screen.getByRole('button', { name: 'Invite person' }))
    await waitFor(() =>
      expect(calls.some((c) => c.path === '/api/admin/users/u9/memberships')).toBe(true),
    )
    const writes = calls.filter((c) => c.method === 'POST').map((c) => c.path)
    expect(writes).toEqual(['/api/users', '/api/admin/users/u9/memberships'])
    expect(calls.find((c) => c.path === '/api/users' && c.method === 'POST')?.body).toMatchObject({
      email: 'new@example.com',
      send_invite: true,
    })
    expect(calls.find((c) => c.path.endsWith('/memberships'))?.body).toEqual({ group_id: 'g1' })
  })

  it('deactivates a person after confirmation', async () => {
    mount({
      'POST /api/users/u1/deactivate': () => json({}),
      'GET /api/admin/service-accounts/u1/bound-apps': () =>
        json({ detail: 'Service account not found' }, 404),
    })
    await screen.findByText('Ada Lovelace')
    await userEvent.click(screen.getByRole('switch', { name: 'Active — ada@example.com' }))
    const dialog = await screen.findByRole('dialog', { name: 'Deactivate this person?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Deactivate' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.path === '/api/users/u1/deactivate')).toBe(
        true,
      ),
    )
  })
  const OWNED = (count: number) => ({
    owner: { id: 'u1', email: 'ada@example.com', name: 'Ada Lovelace', active: true },
    artifact_count: count,
    can_reassign: true,
    data: [],
    warning_counts: {},
    has_more: false,
    next_cursor: null,
    hidden_count: 0,
  })

  it('shows how many artifacts a person owns before deactivating and offers to reassign them after', async () => {
    mount({
      'POST /api/users/u1/deactivate': () => json({}),
      'GET /api/admin/service-accounts/u1/bound-apps': () =>
        json({ detail: 'Service account not found' }, 404),
      'GET /api/admin/artifacts/owned-by/u1': () => json(OWNED(3)),
    })
    await screen.findByText('Ada Lovelace')
    await userEvent.click(screen.getByRole('switch', { name: 'Active — ada@example.com' }))
    const dialog = await screen.findByRole('dialog', { name: 'Deactivate this person?' })
    expect(await within(dialog).findByText(/Owns 3 artifacts/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Deactivate' }))
    expect(
      await screen.findByRole('dialog', { name: 'Hand over 3 artifacts to…' }),
    ).toBeInTheDocument()
  })

  it('says the artifact count is unknown when it cannot be checked, never zero', async () => {
    mount({
      'GET /api/admin/service-accounts/u1/bound-apps': () =>
        json({ detail: 'Service account not found' }, 404),
      'GET /api/admin/artifacts/owned-by/u1': () => json({ detail: 'down' }, 500),
    })
    await screen.findByText('Ada Lovelace')
    await userEvent.click(screen.getByRole('switch', { name: 'Active — ada@example.com' }))
    const dialog = await screen.findByRole('dialog', { name: 'Deactivate this person?' })
    expect(
      await within(dialog).findByText('Could not check which artifacts this person owns.'),
    ).toBeInTheDocument()
    expect(within(dialog).queryByText(/Owns 0/)).not.toBeInTheDocument()
  })
})
