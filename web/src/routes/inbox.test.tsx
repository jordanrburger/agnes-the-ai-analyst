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
  {
    at = PAGE,
    admin = false,
    updatesUnread = 2,
  }: { at?: string; admin?: boolean; updatesUnread?: number } = {},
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
    json({ count: 0, needs_you: needsYou.length, needs_you_new: 0, updates_unread: updatesUnread }),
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
const tab = (name: RegExp) => screen.getByRole('tab', { name })
const rowTitles = () =>
  Array.from(document.querySelectorAll('[data-inbox-row]'), (row) =>
    row.querySelector('[title]')?.getAttribute('title'),
  )

const queue = (id: string, title: string, extra: Partial<Item> = {}) =>
  item(id, title, {
    kind: 'admin_queue',
    reason: 'You are an admin on this instance',
    url: '/admin/store/submissions',
    target_type: 'store_submissions',
    needs_you: true,
    read_at: '2026-10-07T08:00:00Z',
    ...extra,
  })

const backlog = (id: string, title: string, queueKey = 'store_submissions') =>
  queue(id, title, { target_type: 'admin_queue', target_id: queueKey })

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
    expect(screen.getByText('You own this artifact')).toBeInTheDocument()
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
    window.localStorage.setItem(
      'agnes.inbox.display',
      JSON.stringify({ ordering: 'newest', grouping: 'none', unreadFirst: false }),
    )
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
    await userEvent.click(screen.getByRole('button', { name: /^Display/ }))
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
      await screen.findByRole('heading', { level: 2, name: /^Store submission/ }),
    ).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: /^Access request/ })).toBeInTheDocument()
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
    await userEvent.click(screen.getByRole('button', { name: 'Mark all as read' }))
    await waitFor(() => expect(posts()).toContain(`${READ_ALL}?section=updates`))
    await waitFor(() =>
      expect(appToast).toHaveBeenCalledWith({ msg: 'Marked 3 updates as read', kind: 'success' }),
    )
  })

  it('offers Mark all as read only on Updates and only while something is unread', async () => {
    mount([request('r1', 'Lucie wants access')], [[item('m1', 'First')]])
    await screen.findByText('Lucie wants access')
    await waitFor(() => expect(tab(/Updates/).textContent).toContain('2'))
    expect(screen.queryByRole('button', { name: 'Mark all as read' })).not.toBeInTheDocument()
    await userEvent.click(tab(/Updates/))
    expect(await screen.findByRole('button', { name: 'Mark all as read' })).toBeInTheDocument()
    expect(document.querySelector('[data-unread-dot]')).not.toBeNull()
  })

  it('hides Mark all as read when there is nothing unread in Updates', async () => {
    mount([], [[item('m1', 'First', { read_at: '2026-10-07T08:00:00Z' })]], {
      at: `${PAGE}?tab=updates`,
      updatesUnread: 0,
    })
    await screen.findByText('First')
    await waitFor(() => expect(tab(/Updates/)).toHaveAttribute('aria-selected', 'true'))
    expect(screen.queryByRole('button', { name: 'Mark all as read' })).not.toBeInTheDocument()
    expect(document.querySelector('[data-unread-dot]')).toBeNull()
  })

  it('has no actions menu any more', async () => {
    mount([request('r1', 'Lucie wants access')], [[]])
    await screen.findByText('Lucie wants access')
    expect(screen.queryByRole('button', { name: 'Inbox actions' })).not.toBeInTheDocument()
  })

  describe('Sections', () => {
    const adminQueues = () => [
      request('r1', 'Lucie wants access', {
        read_at: '2026-10-07T08:00:00Z',
        created_at: '2026-10-07T10:00:00Z',
      }),
      queue('q1', 'Pack A was blocked', { created_at: '2026-10-07T09:00:00Z' }),
      queue('q2', 'Pack B was blocked', { created_at: '2026-10-07T09:30:00Z' }),
      queue('i1', '#4 Chart is broken', {
        target_type: 'issue_reports',
        created_at: '2026-10-07T11:00:00Z',
      }),
      backlog('b1', '3 store submissions were already waiting'),
    ]

    it('groups an admin into For you and one group per queue, newest queue first', async () => {
      mount(adminQueues(), [[]], { admin: true })
      await screen.findByText('Lucie wants access')
      const headings = screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)
      expect(headings).toEqual([
        expect.stringMatching(/^For you/),
        expect.stringMatching(/^Issue reports/),
        expect.stringMatching(/^Store submissions/),
      ])
      expect(rowTitles()).toEqual([
        'Lucie wants access',
        '#4 Chart is broken',
        'Pack B was blocked',
        'Pack A was blocked',
      ])
    })

    it('keeps the backlog reachable from its queue header instead of as a row', async () => {
      mount(adminQueues(), [[]], { admin: true })
      await screen.findByText('Lucie wants access')
      expect(screen.queryByText('3 store submissions were already waiting')).not.toBeInTheDocument()
      await userEvent.click(screen.getByRole('button', { name: '+3 from before the Inbox' }))
      expect(
        await screen.findByRole('region', { name: '3 store submissions were already waiting' }),
      ).toBeInTheDocument()
    })

    it('shows a queue that has only a backlog with just that link', async () => {
      mount([backlog('b1', '4 issue reports were already waiting', 'issue_reports')], [[]], {
        admin: true,
      })
      const link = await screen.findByRole('button', { name: '4 from before the Inbox' })
      expect(link.closest('section')).toHaveAccessibleName('Issue reports')
      expect(rowTitles()).toEqual([])
    })

    it('shows a non-admin a flat list without headers', async () => {
      mount([request('r1', 'Lucie wants access')], [[]])
      await screen.findByText('Lucie wants access')
      expect(screen.queryAllByRole('heading', { level: 2 })).toEqual([])
    })

    it('keeps Updates flat for an admin', async () => {
      mount([], [[item('m1', 'First')]], { admin: true, at: `${PAGE}?tab=updates` })
      await screen.findByText('First')
      expect(screen.queryAllByRole('heading', { level: 2 })).toEqual([])
    })

    it('shows the backlog as a normal row when grouping by day', async () => {
      window.localStorage.setItem(
        'agnes.inbox.display',
        JSON.stringify({ ordering: 'newest', grouping: 'day', unreadFirst: false }),
      )
      mount([backlog('b1', '3 store submissions were already waiting')], [[]], { admin: true })
      expect(await screen.findByText('3 store submissions were already waiting')).toBeVisible()
    })
  })

  describe('rows', () => {
    it('marks handled, blocked and expiring rows, and nothing else', async () => {
      mount(
        [
          queue('q1', 'Pack A was blocked', { read_at: null }),
          request('r1', 'Lucie wants access', { read_at: '2026-10-07T08:00:00Z' }),
          item('e1', 'Your artifact expires soon', {
            kind: 'artifact_expiry',
            needs_you: true,
            read_at: '2026-10-07T08:00:00Z',
          }),
        ],
        [
          [
            item('h1', 'Petr wanted access', {
              read_at: '2026-10-07T08:00:00Z',
              resolved_at: '2026-10-06T00:00:00Z',
              resolution: 'Approved by Petr',
            }),
          ],
        ],
        { admin: true },
      )
      await screen.findByText('Lucie wants access')
      const status = (title: string) =>
        row(title).querySelector('[data-status]')?.getAttribute('data-status') ?? null
      expect(status('Pack A was blocked')).toBe('blocked')
      expect(status('Your artifact expires soon')).toBe('expiring')
      expect(status('Lucie wants access')).toBeNull()
      await userEvent.click(tab(/Updates/))
      await screen.findByText('Petr wanted access')
      expect(status('Petr wanted access')).toBe('handled')
      expect(screen.getByText('Approved by Petr')).toBeInTheDocument()
    })

    it('shows the body as the second line, falling back to the reason, with no type prefix', async () => {
      mount(
        [
          request('r1', 'Lucie wants access', {
            body: 'requested · Churn drivers',
            read_at: '2026-10-07T08:00:00Z',
          }),
          request('r2', 'Marek wants access', { read_at: '2026-10-07T08:00:00Z' }),
        ],
        [[]],
      )
      expect(await screen.findByText('requested · Churn drivers')).toBeInTheDocument()
      expect(screen.getByText('You own this artifact')).toBeInTheDocument()
    })

    it('in Updates marks only unread rows as new, and lets a read handled row go quiet', async () => {
      mount(
        [],
        [
          [
            item('m1', 'Unread mention'),
            item('m2', 'Read mention', { read_at: '2026-10-07T08:00:00Z' }),
            item('m3', 'Handled elsewhere', {
              read_at: '2026-10-07T08:00:00Z',
              resolved_at: '2026-10-07T09:00:00Z',
              resolution: 'Approved',
            }),
          ],
        ],
        { at: `${PAGE}?tab=updates` },
      )
      await screen.findByText('Unread mention')
      const dotted = (title: string) => row(title).querySelector('[data-new-dot]') !== null
      expect(dotted('Unread mention')).toBe(true)
      expect(dotted('Read mention')).toBe(false)
      expect(dotted('Handled elsewhere')).toBe(false)
      expect(screen.getByText('Read mention')).toHaveStyle({ fontWeight: '400' })
      expect(screen.getByText('Unread mention')).toHaveStyle({ fontWeight: '500' })
    })

    it('keeps Needs you rows at primary weight once they are read', async () => {
      mount([request('r1', 'Lucie wants access', { read_at: '2026-10-07T08:00:00Z' })], [[]])
      const title = await screen.findByText('Lucie wants access')
      expect(title).toHaveStyle({ fontWeight: '500' })
      expect(row('Lucie wants access').querySelector('[data-new-dot]')).toBeNull()
    })

    it('refreshes the counts when a list refetches', async () => {
      mount([request('r1', 'Lucie wants access')], [[]])
      await screen.findByText('Lucie wants access')
      const before = calls.filter((c) => c.path === COUNT).length
      document.dispatchEvent(new Event('visibilitychange'))
      await waitFor(() =>
        expect(calls.filter((c) => c.path === COUNT).length).toBeGreaterThan(before),
      )
    })
  })

  describe('empty pane', () => {
    it('tells an admin how the waiting work splits', async () => {
      mount(
        [
          request('r1', 'Lucie wants access', { read_at: '2026-10-07T08:00:00Z' }),
          queue('q1', 'Pack A was blocked'),
          queue('q2', 'Pack B was blocked'),
        ],
        [[]],
        { admin: true },
      )
      expect(
        await screen.findByText('3 need you · 1 for you, 2 in admin queues'),
      ).toBeInTheDocument()
      expect(screen.getByText('move')).toBeInTheDocument()
      expect(screen.getByText('open')).toBeInTheDocument()
      expect(screen.getByText('close')).toBeInTheDocument()
    })

    it('tells a non-admin only how many need them', async () => {
      mount([request('r1', 'Lucie wants access')], [[]])
      expect(await screen.findByText('1 needs you')).toBeInTheDocument()
    })

    it('says nothing needs you when nothing does', async () => {
      mount([], [[]])
      expect(await screen.findByText('Nothing needs you right now')).toBeInTheDocument()
    })

    it('counts unread updates', async () => {
      mount([], [[item('m1', 'First')]], { at: `${PAGE}?tab=updates` })
      expect(await screen.findByText('2 unread')).toBeInTheDocument()
    })

    it('says you are caught up when no update is unread', async () => {
      mount([], [[item('m1', 'First', { read_at: '2026-10-07T08:00:00Z' })]], {
        at: `${PAGE}?tab=updates`,
        updatesUnread: 0,
      })
      expect(await screen.findByText('You are all caught up')).toBeInTheDocument()
    })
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
