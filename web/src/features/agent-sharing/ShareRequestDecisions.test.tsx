import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { ShareRequestDecisions, type ShareRequestDecisionsProps } from './ShareRequestDecisions'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const request = (id: string, group: string, email = 'dana@example.com') => ({
  request_id: id,
  group_id: `g-${id}`,
  group,
  requested_by_email: email,
  requested_by_owner: true,
  is_everyone: false,
  member_count: 4,
  created_at: '2026-10-07T12:00:00Z',
})

const agent = (id: string, name: string, ownerEmail: string, requests: unknown[]) => ({
  id,
  name,
  slug: id,
  role: '',
  status: 'ready',
  is_default: false,
  owner_id: `u-${id}`,
  owner_email: ownerEmail,
  owner_name: ownerEmail.split('@')[0],
  owner_state: 'active',
  reach: { kind: 'all', knowledge: 0, plugins: 0, knowledge_names: [], plugin_names: [] },
  pending_shares: requests,
  shares: [],
  shares_known: true,
  live_tokens: 0,
  tokens_known: true,
  updated_at: null,
})

const INVENTORY = {
  approvals_enabled: true,
  pending_total: 3,
  rows: [
    agent('a1', 'Pipeline notes', 'dana@example.com', [
      request('r1', 'Finance'),
      request('r2', 'Sales'),
    ]),
    agent('a2', 'Revenue helper', 'ada@example.com', [request('r3', 'Ops', 'ada@example.com')]),
  ],
  total: 2,
  leaver_count: 0,
  leaver_tokens: 0,
  owners: 2,
}

beforeEach(() => {
  vi.stubGlobal('appToast', () => {})
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const { pathname } = new URL(req.url)
    if (req.method === 'GET' && pathname === '/api/admin/agents') return json(INVENTORY)
    if (req.method === 'PATCH' && pathname.startsWith('/api/admin/share-requests/'))
      return json({ id: pathname.split('/').pop() })
    return json({ detail: `unhandled ${req.method} ${pathname}` }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount(props: ShareRequestDecisionsProps = {}) {
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Admin', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/',
    routes: [],
  }
  const root = createRootRoute({ component: Outlet })
  const page = createRoute({
    getParentRoute: () => root,
    path: '/',
    component: () => <ShareRequestDecisions {...props} />,
  })
  const router = createRouter({
    routeTree: root.addChildren([page]),
    context: { api, bootstrap },
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RouterProvider router={router as never} />
    </QueryClientProvider>,
  )
}

describe('ShareRequestDecisions', () => {
  it('lists every waiting request, one card per agent, when unfiltered', async () => {
    mount()
    expect(await screen.findAllByTestId('request-group')).toHaveLength(2)
    expect(screen.getAllByTestId('request-card')).toHaveLength(3)
  })

  it('narrows to one agent with agentId', async () => {
    mount({ agentId: 'a1' })
    const groups = await screen.findAllByTestId('request-group')
    expect(groups).toHaveLength(1)
    expect(within(groups[0]!).getByText('Pipeline notes')).toBeInTheDocument()
    expect(screen.queryByText('Revenue helper')).toBeNull()
    expect(screen.getAllByTestId('request-card')).toHaveLength(2)
  })

  it('narrows to one asker with requestedBy', async () => {
    mount({ requestedBy: 'ADA@example.com' })
    const cards = await screen.findAllByTestId('request-card')
    expect(cards).toHaveLength(1)
    expect(within(cards[0]!).getByText('Wants to share with Ops')).toBeInTheDocument()
  })

  it('says nothing waits when the filter matches no request', async () => {
    mount({ agentId: 'nope' })
    expect(await screen.findByText('Nothing is waiting for you.')).toBeInTheDocument()
  })

  it('calls onDecided with the request id and decision after an approval', async () => {
    const onDecided = vi.fn()
    mount({ agentId: 'a1', onDecided })
    await screen.findAllByTestId('request-group')
    await userEvent.click(
      screen.getByRole('button', { name: 'Approve sharing “Pipeline notes” with Finance' }),
    )
    await waitFor(() => expect(onDecided).toHaveBeenCalledWith('r1', 'approve'))
    expect(onDecided).toHaveBeenCalledTimes(1)
  })

  it('calls onDecided with reject after a decline is confirmed', async () => {
    const onDecided = vi.fn()
    mount({ onDecided })
    await screen.findAllByTestId('request-group')
    await userEvent.click(
      screen.getByRole('button', { name: 'Decline sharing “Revenue helper” with Ops' }),
    )
    const dialog = await screen.findByRole('dialog')
    expect(onDecided).not.toHaveBeenCalled()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Decline' }))
    await waitFor(() => expect(onDecided).toHaveBeenCalledWith('r3', 'reject'))
  })
})
