import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

const group = (id: string, name: string, extra: Record<string, unknown> = {}) => ({
  id,
  name,
  display_name: name,
  is_everyone: false,
  is_system: false,
  is_google_managed: false,
  member_count: 2,
  grant_count: 1,
  ...extra,
})

const OVERVIEW = {
  groups: [
    group('g-fin', 'Finance'),
    group('g-all', 'Everyone', { is_everyone: true, is_system: true, member_count: 5 }),
    group('g-adm', 'Admin', { is_system: true }),
  ],
  audiences: [],
  grants: [
    {
      id: 'gr-1',
      group_id: 'g-fin',
      resource_type: 'data_package',
      resource_id: 'sales',
      requirement: 'available',
      audience: 'g-fin',
      section: 'change_here',
    },
  ],
  resources: [
    {
      type_key: 'data_package',
      type_display: 'Data packages',
      family: 'knowledge',
      family_display: 'Knowledge',
      blocks: [{ id: 'b', name: 'All', items: [{ resource_id: 'sales', name: 'Sales core' }] }],
    },
  ],
  families: [{ key: 'knowledge', display_name: 'Knowledge' }],
  mcp_tool_grants: {},
  account_total: 5,
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const SUPER_ADMIN_OVERVIEW = {
  ...OVERVIEW,
  groups: [
    group('g-fin', 'Finance'),
    group('g-adm', 'Admin', {
      is_system: true,
      display_name: 'Content admin',
      super_admin_only: true,
    }),
    group('g-sa', 'Super Admin', { is_system: true, display_name: 'Super admin' }),
  ],
}

const SUPER_ADMINS = {
  mode: 'on',
  super_admins: [
    { user_id: 'u-root', email: 'root@example.com', name: 'Root', listed: true, active: true },
    {
      user_id: 'u-kim',
      email: 'kim@example.com',
      name: 'Kim',
      listed: false,
      active: true,
      source: 'super_admin',
    },
  ],
}

let overview: unknown = OVERVIEW

beforeEach(() => {
  overview = OVERVIEW
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(new Request(input, init).url)
    if (url.pathname === '/api/admin/access-overview') return json(overview)
    if (url.pathname === '/api/admin/super-admins') return json(SUPER_ADMINS)
    if (url.pathname === '/api/admin/groups/g-adm/members') return json([])
    if (url.pathname === '/api/admin/groups/g-fin/members')
      return json([
        { user_id: 'u1', email: 'ada@example.com', name: 'Ada', active: true, source: 'admin' },
      ])
    if (url.pathname === '/api/users/summary')
      return json({ total: 5, allowed_domains: ['example.com'], google_synced_group_count: 0 })
    if (url.pathname === '/api/admin/agents') return json({ rows: [], pending_total: 0 })
    return json({}, 500)
  })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function mount(url = '/admin/access') {
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: 'u-me', email: 'me@example.com', name: 'Me', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/admin/access',
    routes: [{ path: '/admin/access', spa: true }],
  }
  const history = createMemoryHistory({ initialEntries: [url] })
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RouterProvider router={createAppRouter(bootstrap, api, history)} />
    </QueryClientProvider>,
  )
  return { history }
}

describe('/admin/access by group', () => {
  it('lists Everyone first and system groups last', async () => {
    mount()
    await screen.findByRole('heading', { name: 'Everyone' })
    const titles = screen.getAllByRole('link').map((a) => a.textContent ?? '')
    const order = ['Everyone', 'Finance', 'Admin'].map((n) =>
      titles.findIndex((t) => t.startsWith(n)),
    )
    expect(order).toEqual([...order].sort((a, b) => a - b))
  })

  it('opens a group beside the list with its members and what it can use', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await user.click(await screen.findByRole('link', { name: /^Finance/ }))
    await waitFor(() => expect(history.location.search).toContain('open=g-fin'))
    expect(await screen.findByText('ada@example.com')).toBeInTheDocument()
    expect(screen.getByText('Sales core')).toBeInTheDocument()
  })

  it('takes a legacy ?group= link to the same group', async () => {
    mount('/admin/access?group=g-fin')
    expect(await screen.findByRole('heading', { name: 'Finance' })).toBeInTheDocument()
  })

  it('shows Admin as Content admin and leaves its members to a super admin', async () => {
    overview = SUPER_ADMIN_OVERVIEW
    mount('/admin/access?open=g-adm')
    expect(await screen.findByRole('heading', { name: 'Content admin' })).toBeInTheDocument()
    expect(
      await screen.findByText(/Only a super admin changes who is in Content admin/),
    ).toBeInTheDocument()
    expect(screen.queryByRole('combobox', { name: /Add someone to/ })).not.toBeInTheDocument()
  })

  it('lists the super admins and says which ones instance.yaml names', async () => {
    overview = SUPER_ADMIN_OVERVIEW
    mount('/admin/access?open=g-sa')
    expect(await screen.findByRole('heading', { name: 'Super admin' })).toBeInTheDocument()
    expect(await screen.findByText('root@example.com')).toBeInTheDocument()
    expect(screen.getByText('Listed in instance.yaml')).toBeInTheDocument()
    expect(screen.getByText('Added by a super admin')).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Make someone a super admin' })).toBeInTheDocument()
  })
})
