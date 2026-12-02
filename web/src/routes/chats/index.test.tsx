import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

function json(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })
}

const NOW = new Date().toISOString()
const OLD = new Date(Date.now() - 40 * 86_400_000).toISOString()

function chat(id: string, title: string, agent: string, pinned: boolean, updated: string) {
  return {
    id,
    title,
    href: `/chat?session=${id}`,
    agent_id: agent === 'Agnes' ? null : `agt_${id}`,
    agent_label: agent,
    agent_key: agent.toLowerCase(),
    agent_initials: '',
    agent_kind: agent === 'Agnes' ? 'default' : 'named',
    surface: 'web',
    surface_label: 'Web',
    unattended: false,
    updated_iso: updated,
    pinned,
    archived: false,
    status: 'all|active',
    search: `${title} ${agent}`.toLowerCase(),
    last_message_preview: '',
  }
}

const OVERVIEW = {
  rows: [
    chat('a', 'Orders table owners', 'Data catalog guide', true, NOW),
    chat('b', 'Revenue by region', 'Agnes', true, NOW),
    chat('c', 'Stale customer tables', 'Data catalog guide', true, OLD),
    chat('d', 'Glossary for churn', 'Data catalog guide', false, NOW),
  ],
  counts: { all: 4, active: 4, archived: 0, pinned: 3 },
  agent_options: [
    { key: 'agnes', label: 'Agnes', n: 1 },
    { key: 'data catalog guide', label: 'Data catalog guide', n: 3 },
  ],
  surface_options: [],
}

beforeEach(() => {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const path = new URL(req.url).pathname
    return path === '/api/chat/overview' ? json(OVERVIEW) : json({})
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
  delete document.documentElement.dataset.look
})

function mount() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Acme Data Analyst', brand_short: 'Acme' },
    route: '/chats',
    routes: [{ path: '/chats', spa: true }],
  }
  const router = createAppRouter(
    bootstrap,
    createApiClient('csrf-test', 'http://localhost'),
    createMemoryHistory({ initialEntries: ['/chats'] }),
  )
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

describe('/chats views', () => {
  it.each([
    ['next', ['All', 'Active', 'Archived', 'Pinned']],
    ['classic', ['Active', 'Pinned', 'Archived', 'All']],
  ])(
    'on the %s look orders the tabs and opens on Active',
    async (look, order) => {
      if (look === 'next') document.documentElement.dataset.look = 'next'
      mount()
      await screen.findByText('Glossary for churn', undefined, { timeout: 10_000 })
      const nav = screen.getByRole('navigation', { name: 'Views' })
      const tabs = within(nav).getAllByRole('link')
      expect(tabs.map((t) => t.textContent?.replace(/\d+$/, '').trim())).toEqual(order)
      expect(within(nav).getByRole('link', { current: 'page' }).textContent).toMatch(/^Active/)
      expect(
        screen.getByRole('searchbox', { name: 'Search chats' }).getAttribute('placeholder'),
      ).toBe(
        look === 'next'
          ? 'Ask or search, e.g. pinned chats with the catalog guide this week'
          : 'Search chats',
      )
    },
    20_000,
  )
})

describe('/chats ask', () => {
  it('applies the view, agent and activity a sentence asks for on Enter', async () => {
    document.documentElement.dataset.look = 'next'
    const router = mount()
    await screen.findByText('Glossary for churn', undefined, { timeout: 10_000 })
    const field = screen.getByRole('searchbox', { name: 'Search chats' })
    const sentence = 'pinned chats with the catalog guide this week'
    fireEvent.change(field, { target: { value: sentence } })
    await waitFor(() => expect(screen.getByText('Agnes understood')).toBeTruthy())
    fireEvent.keyDown(field, { key: 'Enter' })

    await waitFor(() =>
      expect(router.state.location.search).toMatchObject({
        view: 'pinned',
        agent: 'Data catalog guide',
        active: 'Last 7 days',
      }),
    )
    expect(screen.getByText('Orders table owners')).toBeTruthy()
    expect(screen.queryByText('Revenue by region')).toBeNull()
    expect(screen.queryByText('Stale customer tables')).toBeNull()
    expect(screen.queryByText('Glossary for churn')).toBeNull()
  }, 20_000)
})

describe('/chats bulk actions', () => {
  it.each([
    ['Archive', 'PUT', null],
    ['Delete', 'DELETE', 'Delete 2'],
  ])(
    '%s on a selection with the home chat acts only on the ordinary chats',
    async (action, method, confirm) => {
      const rows = [
        { ...chat('h', 'Weekly planning', 'Agnes', true, NOW), home: true },
        chat('b', 'Revenue by region', 'Agnes', true, NOW),
        chat('d', 'Glossary for churn', 'Agnes', false, NOW),
      ]
      const calls: string[] = []
      vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = new Request(input, init)
        const path = new URL(req.url).pathname
        if (req.method !== 'GET') calls.push(`${req.method} ${path}`)
        return path === '/api/chat/overview'
          ? json({ ...OVERVIEW, rows, counts: { all: 3, active: 3, archived: 0, pinned: 2 } })
          : json({})
      })
      mount()
      await screen.findByText('Glossary for churn', undefined, { timeout: 10_000 })
      for (const title of ['Weekly planning', 'Revenue by region', 'Glossary for churn']) {
        fireEvent.click(screen.getByRole('checkbox', { name: `Select ${title}` }))
      }
      const bar = screen.getByRole('group', { name: 'Actions for selected chats' })
      fireEvent.click(within(bar).getByRole('button', { name: action }))
      if (confirm) fireEvent.click(await screen.findByRole('button', { name: confirm }))

      const acted = () => calls.filter((c) => c.startsWith(method)).sort()
      await waitFor(() => expect(acted()).toHaveLength(2))
      const suffix = method === 'PUT' ? 'archived' : 'permanent'
      expect(acted()).toEqual(
        ['b', 'd'].map((id) => `${method} /api/chat/sessions/${id}/${suffix}`),
      )
      expect(calls.some((c) => c.includes('/sessions/h/'))).toBe(false)
    },
    20_000,
  )
})
