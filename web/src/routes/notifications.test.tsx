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
  needs_you: boolean
}

const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; search: string }[] = []
const synced: unknown[] = []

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
    url: '/artifacts/a1',
    reason: 'You were mentioned',
    target_type: null,
    target_id: null,
    created_at: new Date().toISOString(),
    read_at: null,
    resolved_at: null,
    needs_you: false,
    ...extra,
  }
}

const request = (id: string, title: string, extra: Partial<Item> = {}) =>
  item(id, title, {
    kind: 'artifact_access_request',
    reason: 'You own this artifact',
    url: '/artifacts/a1#access-requests',
    needs_you: true,
    ...extra,
  })

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  synced.length = 0
  document.body.innerHTML = ''
  ;(window as unknown as { AgnesRailUnread: unknown }).AgnesRailUnread = {
    sync: (counts: unknown) => synced.push(counts),
  }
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

function mount(needsYou: Item[], updatePages: Item[][]) {
  if (!handlers.has(`GET ${LIST}`))
    handlers.set(`GET ${LIST}`, (req) => {
      const params = new URL(req.url).searchParams
      if (params.get('section') === 'needs_you') return json({ items: needsYou, next_cursor: null })
      const before = params.get('before')
      const index = before ? Number(before) : 0
      return json({
        items: updatePages[index] ?? [],
        next_cursor: index + 1 < updatePages.length ? String(index + 1) : null,
      })
    })
  if (!handlers.has(`GET ${COUNT}`))
    handlers.set(`GET ${COUNT}`, () =>
      json({ count: 0, needs_you: needsYou.length, needs_you_new: 0, updates_unread: 0 }),
    )
  if (!handlers.has(`POST ${READ_ALL}`)) handlers.set(`POST ${READ_ALL}`, () => json({ marked: 0 }))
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

const posts = () => calls.filter((c) => c.method === 'POST').map((c) => c.path + c.search)

describe('NotificationsPage', () => {
  it('says the inbox needs Postgres when the API answers the typed 501', async () => {
    handlers.set(`GET ${LIST}`, () =>
      json({ error: 'requires_postgres_backend', detail: 'needs Postgres' }, 501),
    )
    mount([], [])
    expect(
      (
        await screen.findAllByText(
          'Notifications are not available on this instance: they need the Postgres app-state backend.',
        )
      ).length,
    ).toBeGreaterThan(0)
    expect(screen.queryByRole('button', { name: 'Mark updates as read' })).not.toBeInTheDocument()
  })

  it('puts work that needs you first, with its type and a verb, and updates below', async () => {
    mount(
      [request('r1', 'Anna Krejčí requests access to “Churn drivers”')],
      [[item('m1', 'Jana mentioned you in “Q3 plan”', { read_at: '2026-10-07T08:00:00Z' })]],
    )
    const sectionOf = (el: HTMLElement) =>
      el.closest('section.index-section')?.querySelector('h2')?.textContent
    const request_ = await screen.findByText('Anna Krejčí requests access to “Churn drivers”')
    expect(sectionOf(request_)).toBe('Needs you')
    expect(screen.getByText('Access request')).toBeInTheDocument()
    expect(
      screen.getByRole('button', {
        name: 'Review request: Anna Krejčí requests access to “Churn drivers”',
      }),
    ).toBeInTheDocument()
    const mention = await screen.findByText('Jana mentioned you in “Q3 plan”')
    expect(sectionOf(mention)).toBe('Updates')
    expect(screen.getByText('Today')).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'View: Jana mentioned you in “Q3 plan”' }),
    ).toBeInTheDocument()
  })

  it('records that you looked at new work, but keeps it marked new during the visit', async () => {
    mount([request('r1', 'Lucie wants access')], [[]])
    await screen.findByText('Lucie wants access')
    await waitFor(() => expect(posts()).toContain(`${READ_ALL}?section=needs_you`))
    expect(screen.getByText('New')).toBeInTheDocument()
    await waitFor(() => expect(synced.length).toBeGreaterThan(0))
  })

  it('does not record a look when nothing that needs you is new', async () => {
    mount([request('r1', 'Lucie wants access', { read_at: '2026-10-07T08:00:00Z' })], [[]])
    await screen.findByText('Lucie wants access')
    expect(screen.queryByText('New')).not.toBeInTheDocument()
    expect(posts()).toEqual([])
  })

  it('groups admin queues apart from your own work', async () => {
    mount(
      [
        item('q1', '6 submissions need review before publishing', {
          kind: 'admin_queue',
          reason: 'You are an admin on this instance',
          url: '/admin/store/submissions',
          needs_you: true,
          read_at: '2026-10-07T08:00:00Z',
        }),
        request('r1', 'Lucie wants access', { read_at: '2026-10-07T08:00:00Z' }),
      ],
      [[]],
    )
    expect(await screen.findByText('Admin queues')).toBeInTheDocument()
    expect(screen.getByText('Your work')).toBeInTheDocument()
    expect(screen.queryByText('You are an admin on this instance')).not.toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Review: 6 submissions need review before publishing' }),
    ).toBeInTheDocument()
  })

  it('labels each admin item with what it is and keeps the summary row generic', async () => {
    mount(
      [
        item('q1', 'Sales Helper 1.2.0 was blocked by review', {
          kind: 'admin_queue',
          target_type: 'store_submissions',
          target_id: 's1',
          url: '/admin/store/submissions/s1',
          needs_you: true,
        }),
        item('q2', '#42 Export fails', {
          kind: 'admin_queue',
          target_type: 'issue_reports',
          target_id: 'i1',
          url: '/admin/issues?report=42',
          needs_you: true,
        }),
        item('q3', '120 Corporate Memory items were already waiting', {
          kind: 'admin_queue',
          target_type: 'admin_queue',
          target_id: 'memory_items',
          url: '/admin/corporate-memory',
          needs_you: true,
        }),
      ],
      [[]],
    )
    expect(await screen.findByText('Store submission')).toBeInTheDocument()
    expect(screen.getByText('Issue report')).toBeInTheDocument()
    expect(screen.getByText('Admin queue')).toBeInTheDocument()
  })

  it('stops the Needs you count at 99+', async () => {
    const many = Array.from({ length: 120 }, (_, i) =>
      request(`r${i}`, `Request ${i}`, { read_at: '2026-10-07T08:00:00Z' }),
    )
    mount(many, [[]])
    expect(await screen.findByText('99+ items')).toBeInTheDocument()
  })

  it('shows handled work as handled among the updates', async () => {
    mount(
      [],
      [
        [
          request('r2', 'Petr wanted access', {
            needs_you: false,
            resolved_at: '2026-10-06T00:00:00Z',
          }),
        ],
      ],
    )
    expect(await screen.findByText('Petr wanted access')).toBeInTheDocument()
    expect(screen.getByText('Handled')).toBeInTheDocument()
    expect(screen.getByText('Nothing needs you right now.')).toBeInTheDocument()
  })

  it('marks updates as read without touching work that needs you, and says so', async () => {
    const appToast = vi.fn()
    vi.stubGlobal('appToast', appToast)
    handlers.set(`POST ${READ_ALL}`, () => json({ marked: 3 }))
    mount([], [[item('m1', 'First')]])
    await screen.findByText('First')
    await userEvent.click(screen.getByRole('button', { name: 'Mark updates as read' }))
    await waitFor(() => expect(posts()).toContain(`${READ_ALL}?section=updates`))
    await waitFor(() =>
      expect(appToast).toHaveBeenCalledWith({ msg: 'Marked 3 updates as read', kind: 'success' }),
    )
  })

  it('opens an item by marking it read first, never by a mutating GET', async () => {
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign })
    handlers.set('POST /api/notifications/n1/read', () => json({ id: 'n1', read: true }))
    mount([], [[item('n1', 'Access request', { url: '/artifacts/a1#access-requests' })]])
    await userEvent.click(await screen.findByRole('button', { name: 'View: Access request' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/artifacts/a1#access-requests'))
    expect(posts()).toEqual(['/api/notifications/n1/read'])
  })

  it('loads older updates with the cursor', async () => {
    mount([], [[item('n1', 'Newest')], [item('n2', 'Older')]])
    expect(await screen.findByText('Newest')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Load more' }))
    expect(await screen.findByText('Older')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument()
    expect(
      calls.filter((c) => c.path === LIST && c.search.includes('updates')).map((c) => c.search),
    ).toEqual(['?limit=50&section=updates', '?limit=50&section=updates&before=1'])
  })

  it('loads more work that needs you with the cursor', async () => {
    handlers.set(`GET ${LIST}`, (req) => {
      const params = new URL(req.url).searchParams
      if (params.get('section') !== 'needs_you') return json({ items: [], next_cursor: null })
      return params.get('before')
        ? json({ items: [request('r2', 'Marek wants access')], next_cursor: null })
        : json({ items: [request('r1', 'Lucie wants access')], next_cursor: 'c1' })
    })
    handlers.set(`GET ${COUNT}`, () =>
      json({ count: 0, needs_you: 2, needs_you_new: 0, updates_unread: 0 }),
    )
    mount([], [[]])
    expect(await screen.findByText('2 items')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Load more' }))
    expect(await screen.findByText('Marek wants access')).toBeInTheDocument()
    expect(screen.getByText('2 items')).toBeInTheDocument()
  })

  it('counts a backlog bundle by the work it holds', async () => {
    handlers.set(`GET ${LIST}`, (req) => {
      const params = new URL(req.url).searchParams
      if (params.get('section') !== 'needs_you') return json({ items: [], next_cursor: null })
      return json({ items: [request('b1', 'Pending memory items')], next_cursor: null })
    })
    handlers.set(`GET ${COUNT}`, () =>
      json({ count: 0, needs_you: 120, needs_you_new: 0, updates_unread: 0 }),
    )
    mount([], [[]])
    expect(await screen.findByText('99+ items')).toBeInTheDocument()
  })

  it('records a new look when a queue comes back while the page is open', async () => {
    let created = '2026-10-07T08:00:00Z'
    handlers.set(`GET ${LIST}`, (req) => {
      const params = new URL(req.url).searchParams
      if (params.get('section') !== 'needs_you') return json({ items: [], next_cursor: null })
      return json({
        items: [
          request('q1', '3 submissions need review', { kind: 'admin_queue', created_at: created }),
        ],
        next_cursor: null,
      })
    })
    mount([], [[]])
    await screen.findByText('3 submissions need review')
    await waitFor(() => expect(posts().filter((p) => p.includes('needs_you'))).toHaveLength(1))
    created = '2026-10-07T09:00:00Z'
    document.dispatchEvent(new Event('visibilitychange'))
    await waitFor(() => expect(posts().filter((p) => p.includes('needs_you'))).toHaveLength(2))
  })

  it('re-syncs the bell when the tab becomes visible again', async () => {
    mount([], [[item('n1', 'First')]])
    expect(await screen.findByText('First')).toBeInTheDocument()
    synced.length = 0
    document.dispatchEvent(new Event('visibilitychange'))
    await waitFor(() => expect(synced.length).toBeGreaterThan(0))
  })
})
