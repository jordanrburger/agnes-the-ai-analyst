import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PAGE = '/admin/agents'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string }[] = []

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
    calls.push({ method: req.method, path: url.pathname })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const ACTIVE_AGENT = {
  id: 'a1',
  name: 'Revenue helper',
  slug: 'revenue-helper',
  role: 'Answers revenue questions',
  status: 'ready',
  is_default: false,
  owner_id: 'u1',
  owner_email: 'ada@example.com',
  owner_name: 'Ada',
  owner_state: 'active',
  reach: { kind: 'narrowed', knowledge: 2, plugins: 1 },
  shares: [{ group_id: 'g1', group: 'Finance', requirement: 'available' }],
  shares_known: true,
  live_tokens: 0,
  tokens_known: true,
  updated_at: null,
}
const LEAVER_AGENT = {
  ...ACTIVE_AGENT,
  id: 'a2',
  name: 'Churn digger',
  slug: 'churn-digger',
  owner_id: 'u2',
  owner_email: 'bob@example.com',
  owner_name: 'Bob',
  owner_state: 'deactivated',
  reach: { kind: 'all', knowledge: 0, plugins: 0 },
  shares: [],
  live_tokens: 2,
}
const INVENTORY = {
  rows: [ACTIVE_AGENT, LEAVER_AGENT],
  total: 2,
  leaver_count: 1,
  leaver_tokens: 2,
  owners: 2,
}

function rowOf(text: string) {
  return screen.getByText(text).closest('tr') as HTMLElement
}

function mount(overrides: Record<string, Handler> = {}, entry: string = PAGE) {
  handlers.set('GET /api/admin/agents', () => json(INVENTORY))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Admin', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [
      {
        path: PAGE,
        spa: true,
        section_tabs: [
          { label: 'Data packages', href: '/admin/data-packages', active: false },
          { label: 'Agents', href: PAGE, active: true },
        ],
      },
    ],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

describe('AdminAgentsPage', () => {
  it('renders one row per agent with owner, reach, sharing and tokens', async () => {
    mount()
    await screen.findByText('Revenue helper')
    expect(screen.getByText('2 agents · 2 owners')).toBeInTheDocument()
    const active = within(rowOf('Revenue helper'))
    expect(active.getByRole('link', { name: 'Ada' })).toHaveAttribute('href', '/admin/users/u1')
    expect(active.getByText('Narrowed')).toBeInTheDocument()
    expect(active.getByText(/2 sources, 1 tool/)).toBeInTheDocument()
    expect(active.getByRole('link', { name: 'Finance' })).toHaveAttribute('href', '/admin/access')
    expect(active.queryByRole('button', { name: 'Revoke tokens' })).toBeNull()
    const leaver = within(rowOf('Churn digger'))
    expect(leaver.getByText('Left')).toBeInTheDocument()
    expect(leaver.getByText('Everything the owner has')).toBeInTheDocument()
    expect(leaver.getByRole('link', { name: '2' })).toHaveAttribute(
      'href',
      '/admin/tokens?user=bob%40example.com',
    )
  })

  it('warns about agents left behind by people who have left', async () => {
    mount()
    await screen.findByText('Revenue helper')
    expect(screen.getByText('1 agent belongs to people who have left')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Show only these →' })).toHaveAttribute(
      'href',
      '/admin/agents?owner=left',
    )
  })

  it('hides the warning when nobody has left', async () => {
    mount({
      'GET /api/admin/agents': () =>
        json({ ...INVENTORY, rows: [ACTIVE_AGENT], total: 1, leaver_count: 0, leaver_tokens: 0 }),
    })
    await screen.findByText('Revenue helper')
    expect(screen.queryByText(/to people who have left/)).toBeNull()
  })

  it('shows only the left-behind agents when opened with ?owner=left', async () => {
    mount({}, '/admin/agents?owner=left')
    await screen.findByText('Churn digger')
    await waitFor(() => expect(screen.queryByText('Revenue helper')).toBeNull())
  })

  it('syncs the leaver filter with ?owner=left both ways and keeps other choices', async () => {
    const router = mount({}, '/admin/agents?owner=left')
    await screen.findByText('Churn digger')
    await waitFor(() => expect(screen.queryByText('Revenue helper')).toBeNull())
    await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    await userEvent.click(screen.getByRole('button', { name: /^State/ }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Ready' }))
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(screen.getByText('State:')).toBeInTheDocument()
    await router.navigate({ to: '/admin/agents' })
    await screen.findByText('Revenue helper')
    expect(screen.getByText('Churn digger')).toBeInTheDocument()
    expect(screen.queryByText('Left behind:')).toBeNull()
    expect(screen.getByText('State:')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    await userEvent.click(screen.getByRole('button', { name: /^Left behind/ }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Left behind only' }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Left behind only' }))
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(screen.getByText('Revenue helper')).toBeInTheDocument()
    await router.navigate({ to: '/admin/agents', search: { owner: 'left' } })
    await waitFor(() => expect(screen.queryByText('Revenue helper')).toBeNull())
    expect(screen.getByText('Churn digger')).toBeInTheDocument()
    expect(screen.getByText('Left behind:')).toBeInTheDocument()
    expect(screen.getByText('State:')).toBeInTheDocument()
  })

  it('narrows the table by the search term', async () => {
    mount()
    await screen.findByText('Revenue helper')
    await userEvent.type(screen.getByLabelText('Search agents'), 'bob')
    expect(screen.queryByText('Revenue helper')).toBeNull()
    expect(screen.getByText('Churn digger')).toBeInTheDocument()
  })

  it('revokes an agent’s tokens after confirmation', async () => {
    let revoked = false
    mount({
      'POST /api/admin/agents/a2/revoke-tokens': () => {
        revoked = true
        return json({ agent_id: 'a2', revoked: 2 })
      },
    })
    await screen.findByText('Churn digger')
    await userEvent.click(
      within(rowOf('Churn digger')).getByRole('button', { name: 'Revoke tokens' }),
    )
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Revoke the tokens of “Churn digger”?')).toBeInTheDocument()
    expect(
      within(dialog).getByText(/2 live agent tokens will stop working immediately/),
    ).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Revoke tokens' }))
    await screen.findByText('Revoked 2 tokens of “Churn digger”.')
    expect(revoked).toBe(true)
  })

  it('deletes an agent after confirmation', async () => {
    mount({ 'DELETE /api/admin/agents/a1': () => new Response(null, { status: 204 }) })
    await screen.findByText('Revenue helper')
    await userEvent.click(within(rowOf('Revenue helper')).getByRole('button', { name: 'Delete' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Delete “Revenue helper”?')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete agent' }))
    await screen.findByText('Deleted “Revenue helper”.')
    expect(calls.some((c) => c.method === 'DELETE' && c.path === '/api/admin/agents/a1')).toBe(true)
  })

  it('reports a failed delete and keeps the agent', async () => {
    mount({ 'DELETE /api/admin/agents/a1': () => json({ detail: 'agent is busy' }, 409) })
    await screen.findByText('Revenue helper')
    await userEvent.click(within(rowOf('Revenue helper')).getByRole('button', { name: 'Delete' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete agent' }))
    await screen.findByText('Could not delete the agent: agent is busy')
    expect(screen.getByText('Revenue helper')).toBeInTheDocument()
  })

  it('explains an empty instance', async () => {
    mount({
      'GET /api/admin/agents': () =>
        json({ rows: [], total: 0, leaver_count: 0, leaver_tokens: 0, owners: 0 }),
    })
    expect(await screen.findByText('No agents yet')).toBeInTheDocument()
  })
})
