import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PAGE = '/settings/access'

function json(body: unknown) {
  return new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })
}

function source(id: string, name: string) {
  return {
    resource_type: 'mcp_source',
    resource_id: id,
    name,
    href: null,
    unresolved: false,
    via_groups: [{ group_id: 'g1', group_name: 'Everyone', kind: 'group' }],
  }
}

let connectionsDown = false
let extraItems: unknown[] = []

function item(type: string, id: string, name: string, extra: Record<string, unknown> = {}) {
  return {
    resource_type: type,
    resource_id: id,
    name,
    href: null,
    unresolved: false,
    via_groups: [{ group_id: 'everyone', group_name: 'Everyone (workspace)', kind: 'scope' }],
    ...extra,
  }
}

beforeEach(() => {
  connectionsDown = false
  extraItems = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(new Request(input, init).url).pathname
    if (path === '/api/me/profile')
      return json({
        account: { id: '1', email: 'ada@example.com', name: 'Ada', active: true },
        memberships: [],
        is_admin: false,
      })
    if (path === '/api/me/effective-access')
      return json({
        is_admin: false,
        items: [source('notion', 'Notion'), source('wiki', 'Team wiki'), ...extraItems],
        tables: [],
      })
    if (path === '/api/me/connections' && connectionsDown)
      return new Response('{}', { status: 503 })
    if (path === '/api/me/connections')
      return json({
        is_admin: false,
        sources: [{ id: 'notion', name: 'Notion' }],
        source_credentials: [],
        banner: {},
      })
    return new Response('{}', { status: 404 })
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount() {
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
  }
  const router = createAppRouter(
    bootstrap,
    createApiClient('csrf-test', 'http://localhost'),
    createMemoryHistory({ initialEntries: [PAGE] }),
  )
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

it('links a connection only when it has a card on your Connections page', async () => {
  mount()
  expect(await screen.findByRole('link', { name: 'Notion' })).toHaveAttribute(
    'href',
    '/settings/connections?source=notion',
  )
  expect(screen.getByText('Team wiki').closest('a')).toBeNull()
})

it('says where to find connections when they cannot be loaded, without guessing links', async () => {
  connectionsDown = true
  mount()
  expect(await screen.findByRole('link', { name: 'Settings › Connections' })).toHaveAttribute(
    'href',
    '/settings/connections',
  )
  expect(screen.getByText('Notion').closest('a')).toBeNull()
  expect(screen.getByText('Team wiki').closest('a')).toBeNull()
})

it('names resources readably, merges plugins with skills and leaves out removed grants', async () => {
  extraItems = [
    item('marketplace_plugin', 'agent-wallet', 'agent-wallet'),
    item('marketplace_plugin', 'kit/chart-maker', 'kit/chart-maker', { unresolved: true }),
    item('store_entity', 's1', 'Expense policy Q&A'),
  ]
  mount()
  expect(await screen.findByText('Agent wallet')).toBeInTheDocument()
  expect(screen.getByText('Expense policy Q&A')).toBeInTheDocument()
  expect(screen.queryByText(/chart-maker/)).toBeNull()
  expect(screen.queryByText(/no longer exists/)).toBeNull()
  expect(screen.getByText(/1 more grant points to something that was removed/)).toBeInTheDocument()
  expect(screen.getAllByText('Skills and plugins')).toHaveLength(1)
  expect(screen.queryByText('Plugins')).toBeNull()
  expect(screen.queryByText('Everyone (workspace)')).toBeNull()
})
