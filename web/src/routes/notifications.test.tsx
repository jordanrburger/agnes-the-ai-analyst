import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../api/client'
import type { Bootstrap } from '../bootstrap'
import { createAppRouter } from '../router'

const PAGE = '/notifications'
const LIST = '/api/notifications'
const COUNT = '/api/notifications/unread-count'
const READ_ALL = '/api/notifications/read-all'

type Handler = (req: Request) => Response | Promise<Response>
type Item = {
  id: string
  kind: string
  title: string
  body: string | null
  url: string | null
  reason: string
  target_type: string | null
  target_id: string | null
  created_at: string
  read_at: string | null
  resolved_at: string | null
}

const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; search: string }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function item(id: string, title: string, extra: Partial<Item> = {}): Item {
  return {
    id,
    kind: 'artifact_mention',
    title,
    body: null,
    url: null,
    reason: 'You were mentioned',
    target_type: null,
    target_id: null,
    created_at: new Date().toISOString(),
    read_at: null,
    resolved_at: null,
    ...extra,
  }
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  document.body.innerHTML = ''
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    calls.push({ method: req.method, path: url.pathname, search: url.search })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

function railRow(count: number) {
  const row = document.createElement('a')
  row.id = 'nav-notifications'
  if (count) {
    const badge = document.createElement('span')
    badge.className = 'rail-i-attn'
    badge.setAttribute('data-rail-badge', 'notifications')
    badge.textContent = String(count)
    row.appendChild(badge)
  }
  document.body.appendChild(row)
  return row
}

function mount(pages: Item[][], unread: () => number) {
  if (!handlers.has(`GET ${LIST}`))
    handlers.set(`GET ${LIST}`, (req) => {
      const before = new URL(req.url).searchParams.get('before')
      const index = before ? Number(before) : 0
      return json({
        items: pages[index] ?? [],
        next_cursor: index + 1 < pages.length ? String(index + 1) : null,
      })
    })
  handlers.set(`GET ${COUNT}`, () => json({ count: unread() }))
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PAGE] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('NotificationsPage', () => {
  it('says the inbox needs Postgres and offers no mark-all when the API answers the typed 501', async () => {
    handlers.set(`GET ${LIST}`, () =>
      json(
        { error: 'requires_postgres_backend', detail: 'notifications inbox requires Postgres' },
        501,
      ),
    )
    mount([], () => 0)
    expect(
      await screen.findByText(
        'Notifications are not available on this instance: they need the Postgres app-state backend.',
      ),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Mark all as read' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Mark all as read' })).not.toBeInTheDocument()
  })

  it('lists items with their reason and an empty state', async () => {
    mount([[item('n1', 'Jana mentioned you in “Q3 plan”', { body: 'Two replies' })]], () => 1)
    expect(await screen.findByRole('heading', { name: 'Notifications' })).toBeInTheDocument()
    expect(await screen.findByText('Jana mentioned you in “Q3 plan”')).toBeInTheDocument()
    expect(screen.getByText('Two replies')).toBeInTheDocument()
    expect(screen.getByText('You were mentioned')).toBeInTheDocument()
    expect(screen.getByText('Unread:')).toBeInTheDocument()
  })

  it('shows an empty state', async () => {
    mount([[]], () => 0)
    expect(await screen.findByText(/No notifications yet/)).toBeInTheDocument()
  })

  it('marks one read and updates the rail badge', async () => {
    let unread = 2
    const row = railRow(2)
    handlers.set('POST /api/notifications/n1/read', () => {
      unread = 1
      return json({ id: 'n1', read: true })
    })
    mount(
      [[item('n1', 'First'), item('n2', 'Second', { read_at: '2026-10-01T00:00:00Z' })]],
      () => unread,
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Mark as read' }))
    await waitFor(() => expect(row.querySelector('.rail-i-attn')?.textContent).toBe('1'))
    expect(row.getAttribute('aria-label')).toBe('Notifications — 1 unread')
    expect(screen.queryByRole('button', { name: 'Mark as read' })).not.toBeInTheDocument()
  })

  it('shows a handled item as handled, not unread, and offers no mark as read', async () => {
    mount(
      [
        [
          item('n1', 'Jana requests access to “Q3 plan”', {
            reason: 'You own this artifact',
            resolved_at: '2026-10-01T00:00:00Z',
          }),
        ],
      ],
      () => 0,
    )
    expect(await screen.findByText('Jana requests access to “Q3 plan”')).toBeInTheDocument()
    expect(screen.getByText('Handled')).toBeInTheDocument()
    expect(screen.getByText('You own this artifact')).toBeInTheDocument()
    expect(screen.queryByText('Unread:')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Mark as read' })).not.toBeInTheDocument()
  })

  it('opens an item by marking it read first, never by a mutating GET', async () => {
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign })
    handlers.set('POST /api/notifications/n1/read', () => json({ id: 'n1', read: true }))
    mount([[item('n1', 'Access request', { url: '/artifacts/a1#access-requests' })]], () => 0)
    await userEvent.click(await screen.findByRole('button', { name: 'Open' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/artifacts/a1#access-requests'))
    expect(calls.filter((c) => c.method === 'POST').map((c) => c.path)).toEqual([
      '/api/notifications/n1/read',
    ])
  })

  it('marks all as read and clears the badge', async () => {
    let unread = 3
    const row = railRow(3)
    handlers.set(`POST ${READ_ALL}`, () => {
      unread = 0
      return json({ marked: 3 })
    })
    mount([[item('n1', 'First')]], () => unread)
    await userEvent.click(await screen.findByRole('button', { name: 'Mark all as read' }))
    await waitFor(() => expect(row.querySelector('.rail-i-attn')).toBeNull())
    expect(row.getAttribute('aria-label')).toBe('Notifications')
  })

  it('loads the next page with the cursor', async () => {
    mount([[item('n1', 'Newest')], [item('n2', 'Older')]], () => 0)
    expect(await screen.findByText('Newest')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Load more' }))
    expect(await screen.findByText('Older')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument()
    expect(calls.filter((c) => c.path === LIST).map((c) => c.search)).toEqual([
      '?limit=50',
      '?limit=50&before=1',
    ])
  })

  it('re-syncs the rail badge when the tab becomes visible again', async () => {
    let unread = 4
    const row = railRow(4)
    mount([[item('n1', 'First')]], () => unread)
    expect(await screen.findByText('First')).toBeInTheDocument()
    unread = 0
    document.dispatchEvent(new Event('visibilitychange'))
    await waitFor(() => expect(row.querySelector('.rail-i-attn')).toBeNull())
    unread = 2
    window.dispatchEvent(new Event('pageshow'))
    await waitFor(() => expect(row.querySelector('.rail-i-attn')?.textContent).toBe('2'))
    unread = 12
    window.dispatchEvent(new Event('focus'))
    await waitFor(() => expect(row.querySelector('.rail-i-attn')?.textContent).toBe('9+'))
  })
})
