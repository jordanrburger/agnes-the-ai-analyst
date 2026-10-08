import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../api/client'
import type { Bootstrap } from '../bootstrap'
import { createAppRouter } from '../router'
import { InboxTestProviders } from '../features/notifications/testProviders'

const PAGE = '/inbox'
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
  resolution?: string | null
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
  window.localStorage.clear()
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

function mount(
  needsYou: Item[],
  updatePages: Item[][],
  { at = PAGE, admin = false }: { at?: string; admin?: boolean } = {},
) {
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
  handlers.set(`GET ${COUNT}`, () =>
    json({ count: 0, needs_you: needsYou.length, needs_you_new: 0, updates_unread: 2 }),
  )
  if (!handlers.has(`POST ${READ_ALL}`)) handlers.set(`POST ${READ_ALL}`, () => json({ marked: 0 }))
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: admin },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [
      { path: PAGE, spa: true },
      { path: '/me/issues', spa: true, stylesheets: ['/static/css/issues.css?v=1'] },
    ],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [at] }))
  render(
    <InboxTestProviders>
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </InboxTestProviders>,
  )
  return router
}

const posts = () => calls.filter((c) => c.method === 'POST').map((c) => c.path + c.search)
const row = (title: string) => screen.getByText(title).closest('a') as HTMLAnchorElement
const tab = (name: RegExp) => screen.getByRole('radio', { name })
const rowTitles = () =>
  Array.from(document.querySelectorAll('[data-inbox-row]'), (row) =>
    row.querySelector('[title]')?.getAttribute('title'),
  )

const queue = (id: string, title: string, extra: Partial<Item> = {}) =>
  item(id, title, {
    kind: 'admin_queue',
    reason: 'You are an admin on this instance',
    url: '/admin/store/submissions',
    needs_you: true,
    read_at: '2026-10-07T08:00:00Z',
    ...extra,
  })

describe('Inbox', () => {
  it('says the Inbox needs Postgres when the API answers the typed 501', async () => {
    handlers.set(`GET ${LIST}`, () =>
      json({ error: 'requires_postgres_backend', detail: 'needs Postgres' }, 501),
    )
    mount([], [])
    expect(
      await screen.findByText(
        'The Inbox is not available on this instance: it needs the Postgres app-state backend.',
      ),
    ).toBeInTheDocument()
  })

  it('shows Needs you first, with counts on both tabs, and Updates on its own tab', async () => {
    mount(
      [request('r1', 'Anna Krejčí requests access to “Churn drivers”')],
      [[item('m1', 'Jana mentioned you in “Q3 plan”', { read_at: '2026-10-07T08:00:00Z' })]],
    )
    expect(await screen.findByText('Anna Krejčí requests access to “Churn drivers”')).toBeVisible()
    expect(screen.getByRole('heading', { level: 1, name: 'Inbox' })).toBeInTheDocument()
    await waitFor(() => expect(tab(/Needs you/).textContent).toContain('1'))
    await waitFor(() => expect(tab(/Updates/).textContent).toContain('2'))
    expect(screen.getByText('Access request · You own this artifact')).toBeInTheDocument()
    expect(screen.queryByText('Jana mentioned you in “Q3 plan”')).not.toBeInTheDocument()
    await userEvent.click(tab(/Updates/))
    expect(await screen.findByText('Jana mentioned you in “Q3 plan”')).toBeInTheDocument()
    expect(screen.queryByText('Today')).not.toBeInTheDocument()
  })

  it('records that you looked at new work, but keeps it marked new during the visit', async () => {
    mount([request('r1', 'Lucie wants access')], [[]])
    await screen.findByText('Lucie wants access')
    await waitFor(() => expect(posts()).toContain(`${READ_ALL}?section=needs_you`))
    expect(screen.getByText('Unread:')).toBeInTheDocument()
    await waitFor(() => expect(synced.length).toBeGreaterThan(0))
  })

  it('does not record a look when nothing that needs you is new', async () => {
    mount([request('r1', 'Lucie wants access', { read_at: '2026-10-07T08:00:00Z' })], [[]])
    await screen.findByText('Lucie wants access')
    expect(screen.queryByText('Unread:')).not.toBeInTheDocument()
    expect(posts()).toEqual([])
  })

  it('lists admin queues and your own work in one list, newest first', async () => {
    mount(
      [
        queue('q1', '6 submissions need review before publishing', {
          created_at: '2026-10-07T09:00:00Z',
        }),
        request('r1', 'Lucie wants access', {
          read_at: '2026-10-07T08:00:00Z',
          created_at: '2026-10-07T10:00:00Z',
        }),
      ],
      [[]],
      { admin: true },
    )
    await screen.findByText('Lucie wants access')
    expect(screen.queryByText('Admin queues')).not.toBeInTheDocument()
    expect(rowTitles()).toEqual([
      'Lucie wants access',
      '6 submissions need review before publishing',
    ])
    expect(screen.queryByText('You are an admin on this instance')).not.toBeInTheDocument()
  })

  it('groups and orders the list from Display, and remembers it', async () => {
    mount(
      [
        queue('q1', '6 submissions need review before publishing', {
          created_at: '2026-10-07T09:00:00Z',
          read_at: null,
        }),
        request('r1', 'Lucie wants access', {
          read_at: '2026-10-07T08:00:00Z',
          created_at: '2026-10-07T10:00:00Z',
        }),
      ],
      [[]],
      { admin: true },
    )
    await screen.findByText('Lucie wants access')
    await userEvent.click(screen.getByRole('button', { name: 'Display' }))
    await userEvent.click(screen.getByRole('switch', { name: 'Show unread first' }))
    await waitFor(() =>
      expect(JSON.parse(window.localStorage.getItem('agnes.inbox.display') ?? '{}')).toEqual({
        ordering: 'newest',
        grouping: 'none',
        unreadFirst: true,
      }),
    )
    expect(rowTitles()).toEqual([
      '6 submissions need review before publishing',
      'Lucie wants access',
    ])
    expect(
      screen.getByRole('button', { name: 'Display (changed)', hidden: true }),
    ).toBeInTheDocument()
  })

  it('shows the grouping saved in Display', async () => {
    window.localStorage.setItem(
      'agnes.inbox.display',
      JSON.stringify({ ordering: 'oldest', grouping: 'type', unreadFirst: false }),
    )
    mount(
      [
        queue('q1', '6 submissions need review before publishing', {
          created_at: '2026-10-07T09:00:00Z',
        }),
        request('r1', 'Lucie wants access', {
          read_at: '2026-10-07T08:00:00Z',
          created_at: '2026-10-07T10:00:00Z',
        }),
      ],
      [[]],
      { admin: true },
    )
    expect(
      await screen.findByRole('heading', { level: 2, name: 'Admin queue' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: 'Access request' })).toBeInTheDocument()
    expect(rowTitles()).toEqual([
      '6 submissions need review before publishing',
      'Lucie wants access',
    ])
  })

  it('filters by type within the tab and keeps the filter in the address', async () => {
    const router = mount(
      [
        queue('q1', '6 submissions need review before publishing'),
        request('r1', 'Lucie wants access', { read_at: '2026-10-07T08:00:00Z' }),
      ],
      [[]],
      { at: `${PAGE}?type=Access%20request`, admin: true },
    )
    expect(await screen.findByText('Lucie wants access')).toBeInTheDocument()
    expect(
      screen.queryByText('6 submissions need review before publishing'),
    ).not.toBeInTheDocument()
    expect(router.state.location.search).toEqual({ type: 'Access request' })
    await userEvent.click(screen.getByRole('button', { name: 'Clear all' }))
    expect(
      await screen.findByText('6 submissions need review before publishing'),
    ).toBeInTheDocument()
  })

  it('opens an item without a page of its own as a summary, and marks it read', async () => {
    handlers.set('POST /api/notifications/m1/read', () => json({ id: 'm1', read: true }))
    mount(
      [],
      [
        [
          item('m1', 'Petr wanted access', {
            url: null,
            resolved_at: '2026-10-06T00:00:00Z',
            resolution: 'Approved by Petr',
          }),
        ],
      ],
      { at: `${PAGE}?tab=updates` },
    )
    await userEvent.click(await screenFindRow('Petr wanted access'))
    const region = await screen.findByRole('region', { name: 'Petr wanted access' })
    expect(within(region).getByText('Handled: Approved by Petr')).toBeInTheDocument()
    expect(within(region).getByText('This notification has no page to open.')).toBeInTheDocument()
    await waitFor(() => expect(posts()).toContain('/api/notifications/m1/read'))
  })

  it('shows a summary with Open page for an older page, marking it read first', async () => {
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign, origin: 'http://localhost' })
    handlers.set('POST /api/notifications/r1/read', () => json({ id: 'r1', read: true }))
    mount([request('r1', 'Lucie wants access', { read_at: '2026-10-07T08:00:00Z' })], [[]], {
      at: `${PAGE}?item=r1`,
    })
    const region = await screen.findByRole('region', { name: 'Lucie wants access' })
    expect(within(region).getByText('You own this artifact')).toBeInTheDocument()
    await userEvent.click(within(region).getByRole('link', { name: 'Open page' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/artifacts/a1#access-requests'))
    expect(posts()).toEqual([])
  })

  it('renders a React destination natively in the pane', async () => {
    mount(
      [],
      [
        [
          item('s1', 'Support replied to your report', {
            kind: 'issue_support_reply',
            url: '/me/issues',
            read_at: '2026-10-07T08:00:00Z',
          }),
        ],
      ],
      { at: `${PAGE}?tab=updates&item=s1` },
    )
    const region = await screen.findByRole('region', { name: 'Support replied to your report' })
    expect(await within(region).findByRole('heading', { name: 'My reports' })).toBeInTheDocument()
    expect(within(region).getByRole('link', { name: /Open full page/ })).toBeInTheDocument()
  })

  it('loads the hosted page stylesheet while it is open, and marks a linked item read', async () => {
    handlers.set('POST /api/notifications/s1/read', () => json({ id: 's1', read: true }))
    mount(
      [],
      [
        [
          item('s1', 'Support replied to your report', {
            kind: 'issue_support_reply',
            url: '/me/issues',
          }),
        ],
      ],
      { at: `${PAGE}?tab=updates&item=s1` },
    )
    const region = await screen.findByRole('region', { name: 'Support replied to your report' })
    await within(region).findByRole('heading', { name: 'My reports' })
    const sheet = () => document.head.querySelector('link[href="/static/css/issues.css?v=1"]')
    expect(sheet()).not.toBeNull()
    await waitFor(() => expect(posts()).toEqual(['/api/notifications/s1/read']))
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(sheet()).toBeNull())
  })

  it('leaves the arrow keys to the open page after a click inside it', async () => {
    const router = mount(
      [
        request('r1', 'First request', { read_at: '2026-10-07T08:00:00Z' }),
        request('r2', 'Second request', { read_at: '2026-10-07T08:00:00Z' }),
      ],
      [[]],
      { at: `${PAGE}?item=r1` },
    )
    const region = await screen.findByRole('region', { name: 'First request' })
    await userEvent.click(within(region).getByText('Why you got it'))
    await userEvent.keyboard('{ArrowDown}')
    expect(router.state.location.search).toEqual({ item: 'r1' })
  })

  it('moves with the arrow keys, opens with Enter and closes with Esc', async () => {
    const router = mount(
      [
        request('r1', 'First request', { read_at: '2026-10-07T08:00:00Z' }),
        request('r2', 'Second request', { read_at: '2026-10-07T08:00:00Z' }),
      ],
      [[]],
    )
    await screen.findByText('First request')
    await userEvent.keyboard('{ArrowDown}')
    expect(row('First request')).toHaveFocus()
    await userEvent.keyboard('{ArrowDown}')
    expect(row('Second request')).toHaveFocus()
    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(router.state.location.search).toEqual({ item: 'r2' }))
    expect(await screen.findByRole('region', { name: 'Second request' })).toBeInTheDocument()
    await userEvent.keyboard('{ArrowUp}')
    await waitFor(() => expect(router.state.location.search).toEqual({ item: 'r1' }))
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(router.state.location.search).toEqual({}))
    expect(screen.queryByRole('region', { name: 'First request' })).not.toBeInTheDocument()
    await waitFor(() => expect(row('First request')).toHaveFocus())
  })

  it('closes after switching items instead of going back to the previous one', async () => {
    const router = mount(
      [
        request('r1', 'First request', { read_at: '2026-10-07T08:00:00Z' }),
        request('r2', 'Second request', { read_at: '2026-10-07T08:00:00Z' }),
      ],
      [[]],
    )
    await userEvent.click(await screen.findByText('First request'))
    await waitFor(() => expect(router.state.location.search).toEqual({ item: 'r1' }))
    await userEvent.click(screen.getByText('Second request'))
    await waitFor(() => expect(router.state.location.search).toEqual({ item: 'r2' }))
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(router.state.location.search).toEqual({}))
    expect(screen.queryByRole('region', { name: 'First request' })).not.toBeInTheDocument()
  })

  it('marks the open row, and → moves focus into the open item', async () => {
    mount([request('r1', 'First request', { read_at: '2026-10-07T08:00:00Z' })], [[]], {
      at: `${PAGE}?item=r1`,
    })
    const region = await screen.findByRole('region', { name: 'First request' })
    const open = document.querySelector<HTMLAnchorElement>('[data-inbox-row="r1"]')!
    expect(open).toHaveAttribute('aria-current')
    open.focus()
    await userEvent.keyboard('{ArrowRight}')
    expect(region).toHaveFocus()
  })

  it('waits for the lists before saying a linked item is gone', async () => {
    let release: () => void = () => undefined
    const gate = new Promise<void>((resolve) => (release = resolve))
    handlers.set(`GET ${LIST}`, async () => {
      await gate
      return json({ items: [], next_cursor: null })
    })
    mount([], [], { at: `${PAGE}?item=gone` })
    expect(await screen.findByText('Loading the notification…')).toBeInTheDocument()
    release()
    expect(
      await screen.findByText(
        'This notification is not in your Inbox any more, or it is further down the list.',
      ),
    ).toBeInTheDocument()
  })

  it('ignores the arrow keys while typing in a field', async () => {
    mount([request('r1', 'First request', { read_at: '2026-10-07T08:00:00Z' })], [[]])
    await screen.findByText('First request')
    const input = document.createElement('input')
    document.body.appendChild(input)
    input.focus()
    await userEvent.keyboard('{ArrowDown}')
    expect(input).toHaveFocus()
  })

  it('marks updates as read without touching work that needs you, and says so', async () => {
    const appToast = vi.fn()
    vi.stubGlobal('appToast', appToast)
    handlers.set(`POST ${READ_ALL}`, () => json({ marked: 3 }))
    mount([], [[item('m1', 'First')]], { at: `${PAGE}?tab=updates` })
    await screen.findByText('First')
    await userEvent.click(screen.getByRole('button', { name: 'Inbox actions' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Mark all updates as read' }))
    await waitFor(() => expect(posts()).toContain(`${READ_ALL}?section=updates`))
    await waitFor(() =>
      expect(appToast).toHaveBeenCalledWith({ msg: 'Marked 3 updates as read', kind: 'success' }),
    )
  })

  it('loads older updates with the cursor', async () => {
    mount([], [[item('n1', 'Newest')], [item('n2', 'Older')]], { at: `${PAGE}?tab=updates` })
    expect(await screen.findByText('Newest')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Load more' }))
    expect(await screen.findByText('Older')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument()
  })

  it('loads more work that needs you with the cursor', async () => {
    handlers.set(`GET ${LIST}`, (req) => {
      const params = new URL(req.url).searchParams
      if (params.get('section') !== 'needs_you') return json({ items: [], next_cursor: null })
      return params.get('before')
        ? json({ items: [request('r2', 'Marek wants access')], next_cursor: null })
        : json({ items: [request('r1', 'Lucie wants access')], next_cursor: 'c1' })
    })
    mount([], [[]])
    expect(await screen.findByText('Lucie wants access')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Load more' }))
    expect(await screen.findByText('Marek wants access')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument()
  })

  it('records a new look when a queue comes back while the page is open', async () => {
    let created = '2026-10-07T08:00:00Z'
    handlers.set(`GET ${LIST}`, (req) => {
      const params = new URL(req.url).searchParams
      if (params.get('section') !== 'needs_you') return json({ items: [], next_cursor: null })
      return json({
        items: [queue('q1', '3 submissions need review', { read_at: null, created_at: created })],
        next_cursor: null,
      })
    })
    mount([], [[]], { admin: true })
    await screen.findByText('3 submissions need review')
    await waitFor(() => expect(posts().filter((p) => p.includes('needs_you'))).toHaveLength(1))
    created = '2026-10-07T09:00:00Z'
    document.dispatchEvent(new Event('visibilitychange'))
    await waitFor(() => expect(posts().filter((p) => p.includes('needs_you'))).toHaveLength(2))
  })

  it('re-syncs the bell when the tab becomes visible again', async () => {
    mount([], [[item('n1', 'First')]])
    await screen.findByText('Nothing needs you right now.')
    synced.length = 0
    document.dispatchEvent(new Event('visibilitychange'))
    await waitFor(() => expect(synced.length).toBeGreaterThan(0))
  })

  it('on a phone shows the list, then the item full screen with Back', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: true,
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }))
    const router = mount(
      [request('r1', 'Lucie wants access', { read_at: '2026-10-07T08:00:00Z' })],
      [[]],
    )
    await userEvent.click(await screenFindRow('Lucie wants access'))
    expect(await screen.findByRole('region', { name: 'Lucie wants access' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { level: 1, name: 'Inbox' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Back' }))
    await waitFor(() => expect(router.state.location.search).toEqual({}))
    expect(await screen.findByRole('heading', { level: 1, name: 'Inbox' })).toBeInTheDocument()
  })
})

async function screenFindRow(title: string) {
  await screen.findByText(title)
  return row(title)
}
