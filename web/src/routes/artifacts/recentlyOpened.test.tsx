import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const requests: Request[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const OPENED = '2026-11-10T09:00:00Z'

const HISTORY = {
  items: [
    {
      artifact_id: 'a-open',
      last_opened_at: OPENED,
      accessible: true,
      title: 'Pricing review',
      owner_name: 'Grace Hopper',
      web_url: '/artifacts/a-open',
    },
    {
      artifact_id: 'a-gone',
      last_opened_at: OPENED,
      accessible: false,
      title_seen: 'Old board deck',
    },
  ],
  next_cursor: null,
  effective_retention_days: 90,
  source: 'server',
}

const SETTINGS = {
  effective_retention_days: 90,
  user_retention_days: null,
  server_retention_days: 90,
}

beforeEach(() => {
  window.localStorage.setItem('agnes.artifacts-filters.layout', 'list')
  handlers.clear()
  requests.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    requests.push(req.clone())
    const handler = handlers.get(`${req.method} ${new URL(req.url).pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${req.url}` }, 500)
    return handler(req)
  })
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

function mount(recentlyOpened: boolean, url = '/artifacts') {
  handlers.set('GET /api/artifacts', () =>
    json({ data: [], total: 0, limit: 200, offset: 0, view: 'all' }),
  )
  handlers.set('GET /api/artifacts/facets', () => json({ status: {}, total: 0 }))
  handlers.set('GET /api/data-apps', () => json([]))
  handlers.set('GET /api/me/recent-artifacts', () => json(HISTORY))
  handlers.set('GET /api/me/recent-artifacts/settings', () => json(SETTINGS))
  handlers.set('DELETE /api/me/recent-artifacts', () => new Response(null, { status: 204 }))
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: 'u-me', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/artifacts',
    routes: [{ path: '/artifacts', spa: true }],
    artifacts: { public_links: true, default_visibility: 'instance', host: null },
    switches: { artifact_recently_opened: recentlyOpened },
  }
  const history = createMemoryHistory({ initialEntries: [url] })
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={createAppRouter(bootstrap, api, history)} />
    </QueryClientProvider>,
  )
}

const views = () => screen.findByRole('navigation', { name: 'Views' })

const historyReads = () =>
  requests.filter(
    (r) => r.method === 'GET' && new URL(r.url).pathname === '/api/me/recent-artifacts',
  ).length

describe('Recently opened', () => {
  it('has no tab and loads no history while the switch is off', async () => {
    mount(false, '/artifacts?view=recent')
    const nav = await views()
    expect(within(nav).queryByRole('link', { name: /Recently opened/ })).not.toBeInTheDocument()
    await waitFor(() =>
      expect(within(nav).getByRole('link', { current: 'page' })).toHaveTextContent('All I can see'),
    )
    expect(historyReads()).toBe(0)
  })

  it('shows a row you can no longer open as a dead row that only offers removal', async () => {
    mount(true, '/artifacts?view=recent')
    const open = await screen.findByText('Pricing review')
    expect(open.closest('a')).toHaveAttribute('href', '/artifacts/a-open')
    const gone = screen.getByText('Old board deck').closest('[role="listitem"]') as HTMLElement
    expect(within(gone).getByText('You no longer have access')).toBeInTheDocument()
    expect(within(gone).queryByRole('link')).not.toBeInTheDocument()
    expect(within(gone).getAllByRole('button').map((b) => b.getAttribute('aria-label'))).toEqual([
      'Remove “Old board deck” from history',
    ])
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('search')).not.toBeInTheDocument()
  })

  it('Clear history asks first, then deletes the history and reads it again', async () => {
    const user = userEvent.setup()
    mount(true)
    await user.click(within(await views()).getByRole('link', { name: /Recently opened/ }))
    await screen.findByText('Pricing review')
    const before = historyReads()
    await user.click(screen.getByRole('button', { name: 'Clear history' }))
    const dialog = await screen.findByRole('dialog')
    expect(requests.some((r) => r.method === 'DELETE')).toBe(false)
    await user.click(within(dialog).getByRole('button', { name: 'Clear history' }))
    await waitFor(() =>
      expect(
        requests.filter(
          (r) => r.method === 'DELETE' && new URL(r.url).pathname === '/api/me/recent-artifacts',
        ),
      ).toHaveLength(1),
    )
    await waitFor(() => expect(historyReads()).toBeGreaterThan(before))
  })
})
