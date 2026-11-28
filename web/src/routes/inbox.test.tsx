import { MutationObserver, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../api/client'
import type { Bootstrap } from '../bootstrap'
import { createAppRouter } from '../router'
import { noteHandled } from '../handledNote'
import {
  clickToastAction,
  shownToasts,
  shownToastTexts,
  toastAction,
  toastShown,
} from '../test-toasts'
import { hasOpenDialog } from '../features/notifications/openDialog'
import { SPLIT_QUERY } from '../patterns/useNarrow'
import { approvalState } from '../features/notifications/useInboxResolve'
import { inboxTiming } from '../features/notifications/InboxPage'
import { InboxTestProviders } from '../features/notifications/testProviders'
import { handoff } from './__root'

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
  upkeep?: boolean
}

let countOverride: (() => unknown) | null = null
let lastClient: QueryClient | null = null
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; search: string }[] = []
const synced: unknown[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const CREATED_AT = new Date().toISOString()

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
    created_at: CREATED_AT,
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
  handlers.set('GET /api/artifacts/access-requests', (req) =>
    json({
      items: [
        {
          id: new URL(req.url).searchParams.get('request_id'),
          data_outcome: { data: 'no_shared_data', approvable: true, blockers: [] },
        },
      ],
    }),
  )
  countOverride = null
  inboxTiming.staleMs = 0
  calls.length = 0
  synced.length = 0
  document.body.querySelectorAll(':scope > :not([data-toast-host])').forEach((el) => el.remove())
  document.body.insertAdjacentHTML(
    'beforeend',
    '<div id="issue-dialog" class="modal-backdrop" role="dialog" aria-modal="true" style="display:none"></div>',
  )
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
afterEach(() => {
  vi.unstubAllGlobals()
  delete document.documentElement.dataset.look
})

function mount(
  needsYou: Item[],
  updatePages: Item[][],
  {
    at = PAGE,
    admin = false,
    updatesUnread = 2,
    needsYouNew = 0,
    look = true,
  }: {
    at?: string
    admin?: boolean
    updatesUnread?: number
    needsYouNew?: number
    look?: boolean
  } = {},
) {
  if (look) document.documentElement.dataset.look = 'next'
  else delete document.documentElement.dataset.look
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
    countOverride
      ? json(countOverride())
      : json({
          count: 0,
          needs_you: needsYou.filter((row) => !row.upkeep).length,
          needs_fixing: needsYou.filter((row) => row.upkeep).length,
          needs_you_new: needsYouNew,
          updates_unread: updatesUnread,
        }),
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
      { path: '/chat', spa: true },
    ],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [at] }))
  lastClient = queryClient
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
  Array.from(document.querySelectorAll('[data-inbox-row]:not([data-backlog-row])'), (row) =>
    row.getAttribute('title'),
  )
const quiet = (el: Element) => el.closest('.list-row')?.hasAttribute('data-muted') ?? false

const queue = (id: string, title: string, extra: Partial<Item> = {}) =>
  item(id, title, {
    kind: 'admin_queue',
    reason: 'You are an admin on this instance',
    url: '/admin/store/submissions',
    target_type: 'store_submissions',
    needs_you: true,
    upkeep: true,
    read_at: '2026-10-07T08:00:00Z',
    ...extra,
  })

const backlog = (id: string, title: string, queueKey = 'store_submissions') =>
  queue(id, title, { target_type: 'admin_queue', target_id: queueKey })

function serveFailedAgent() {
  handlers.set('GET /api/v1/agents/index', () =>
    json({
      agents: [
        {
          id: 'a1',
          name: 'Pipeline digest',
          status: 'ready',
          is_default: false,
          failed: true,
          stuck: false,
          running: false,
          asking: 0,
          updated_at: '2026-10-07T08:00:00Z',
          ownership: { kind: 'own', owner_active: true },
        },
      ],
    }),
  )
  handlers.set('GET /api/v1/agent-schedules', () => json({ data: [] }))
}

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
    expect(screen.getByRole('heading', { level: 2, name: /^Today/ })).toBeInTheDocument()
  })

  it('tells the server you have seen new work, without marking anything read', async () => {
    handlers.set('POST /api/notifications/seen', () => new Response(null, { status: 204 }))
    mount([request('r1', 'Lucie wants access')], [[]], { needsYouNew: 1 })
    await screen.findByText('Lucie wants access')
    await waitFor(() => expect(posts()).toContain('/api/notifications/seen'))
    expect(posts()).not.toContain(`${READ_ALL}?section=needs_you`)
    expect(screen.getByText('Unread:')).toBeInTheDocument()
    await waitFor(() => expect(synced.length).toBeGreaterThan(0))
  })

  it('does not post a look when nothing is new, and an old server’s 404 is harmless', async () => {
    mount([request('r1', 'Lucie wants access', { read_at: '2026-10-07T08:00:00Z' })], [[]])
    await screen.findByText('Lucie wants access')
    expect(screen.queryByText('Unread:')).not.toBeInTheDocument()
    expect(posts()).toEqual([])
    cleanup()
    handlers.delete(`GET ${LIST}`)
    mount([request('r1', 'Lucie wants access')], [[]], { needsYouNew: 1 })
    expect(await screen.findByText('Lucie wants access')).toBeInTheDocument()
    await waitFor(() => expect(posts()).toContain('/api/notifications/seen'))
    expect(screen.getByText('Lucie wants access')).toBeInTheDocument()
  })

  it('keeps a Needs you row bold until it is opened or marked read', async () => {
    let readAt: string | null = null
    handlers.set('POST /api/notifications/seen', () => new Response(null, { status: 204 }))
    handlers.set('POST /api/notifications/r1/read', () => {
      readAt = '2026-10-07T08:00:00Z'
      return json({ id: 'r1', read: true })
    })
    handlers.set(`GET ${LIST}`, (req) =>
      new URL(req.url).searchParams.get('section') === 'needs_you'
        ? json({
            items: [request('r1', 'Lucie wants access', { read_at: readAt })],
            next_cursor: null,
          })
        : json({ items: [], next_cursor: null }),
    )
    mount([], [[]], { needsYouNew: 1 })
    const title = await screen.findByText('Lucie wants access')
    expect(quiet(title)).toBe(false)
    await userEvent.click(title)
    await waitFor(() => expect(posts()).toContain('/api/notifications/r1/read'))
    await waitFor(() => expect(quiet(document.querySelector('[data-inbox-row="r1"]')!)).toBe(true))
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
      'agnes.inbox.display.needs_you',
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
      expect(
        JSON.parse(window.localStorage.getItem('agnes.inbox.display.needs_you') ?? '{}'),
      ).toEqual({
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
      'agnes.inbox.display.needs_you',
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
    expect(within(region).getByText('Approved by Petr')).toBeInTheDocument()
    expect(within(region).queryByText(/no page to open/)).toBeNull()
    expect(within(region).queryByRole('link')).toBeNull()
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
    await waitFor(() => expect(region.querySelector('.index-page')).not.toBeNull())
    expect(within(region).queryByRole('heading', { name: 'My reports' })).not.toBeInTheDocument()
    expect(region.querySelector('[data-pane-host]')).not.toBeNull()
    expect(within(region).getByRole('link', { name: /Open full page/ })).toBeInTheDocument()
  })

  it('loads the page a pane link leads to in full, so its own frame and rail come with it', async () => {
    const go = vi.spyOn(handoff, 'go').mockImplementation(() => {})
    const report = {
      id: 'i1',
      number: 42,
      title: 'Export button does nothing',
      status: 'open',
      created_by: '1',
      created_by_email: 'ada@example.com',
      external_key: null,
      external_category: null,
      external_error: null,
      last_activity_at: '2026-09-20T10:00:00Z',
      created_at: '2026-09-20T09:00:00Z',
    }
    handlers.set('GET /api/issues/mine', () =>
      json({ data: [report], count: 1, categorizes: true }),
    )
    handlers.set('GET /api/issues/i1', () =>
      json({
        ...report,
        kind: 'bug',
        body: 'Clicking Export shows a spinner forever.',
        source_surface: 'web',
        page_url: null,
        context_json: { chat_session_id: 's-77' },
        comment_count: 0,
        comments: [],
        max_upload_bytes: 50_000_000,
      }),
    )
    const router = mount(
      [],
      [
        [
          item('s1', 'Support replied to your report', {
            kind: 'issue_support_reply',
            url: '/me/issues?report=i1',
            read_at: '2026-10-07T08:00:00Z',
          }),
        ],
      ],
      { at: `${PAGE}?tab=updates&item=s1` },
    )
    const region = await screen.findByRole('region', { name: 'Support replied to your report' })
    await userEvent.click(await within(region).findByRole('link', { name: 's-77' }))
    await waitFor(() => expect(go).toHaveBeenCalledWith('/chat?session=s-77'))
    expect(router.state.location.pathname).toBe(PAGE)
    go.mockRestore()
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
    await waitFor(() => expect(region.querySelector('.index-page')).not.toBeNull())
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
    await userEvent.click(within(region).getByText('You own this artifact'))
    await userEvent.keyboard('{ArrowDown}')
    expect(router.state.location.search).toEqual({ item: 'r1' })
  })

  it('moves with the arrow keys or j and k, opens with Enter only on a focused row and closes with Esc', async () => {
    const router = mount(
      [
        request('r1', 'First request', { read_at: '2026-10-07T08:00:00Z' }),
        request('r2', 'Second request', { read_at: '2026-10-07T08:00:00Z' }),
      ],
      [[]],
    )
    await screen.findByText('First request')
    await userEvent.keyboard('{Enter}')
    expect(router.state.location.search).toEqual({})
    await userEvent.keyboard('{ArrowDown}')
    expect(row('First request')).toHaveFocus()
    await userEvent.keyboard('{ArrowDown}')
    expect(row('Second request')).toHaveFocus()
    await userEvent.keyboard('k')
    expect(row('First request')).toHaveFocus()
    await userEvent.keyboard('j')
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
    await waitFor(() => expect(document.querySelector('[data-pane-skeleton]')).not.toBeNull())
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
    handlers.set(`POST ${READ_ALL}`, () => json({ marked: 3 }))
    mount([], [[item('m1', 'First')]], { at: `${PAGE}?tab=updates` })
    await screen.findByText('First')
    await chooseAction('Mark all as read')
    await waitFor(() => expect(posts()).toContain(`${READ_ALL}?section=updates`))
    await toastShown('Marked 3 updates as read', 'success')
  })

  it('offers Mark all as read only on Updates and only while something is unread', async () => {
    mount([request('r1', 'Lucie wants access')], [[item('m1', 'First')]])
    await screen.findByText('Lucie wants access')
    await waitFor(() => expect(tab(/Updates/).textContent).toContain('2'))
    expect(screen.queryByRole('button', { name: 'Inbox actions' })).not.toBeInTheDocument()
    await userEvent.click(tab(/Updates/))
    await userEvent.click(await screen.findByRole('button', { name: 'Inbox actions' }))
    expect(await screen.findByRole('menuitem', { name: 'Mark all as read' })).toBeEnabled()
    expect(screen.queryByRole('menuitem', { name: 'Delete all read' })).not.toBeInTheDocument()
    expect(document.querySelector('[data-unread-dot]')).not.toBeNull()
  })

  it('hides Mark all as read when there is nothing unread in Updates', async () => {
    mount([], [[item('m1', 'First', { read_at: '2026-10-07T08:00:00Z' })]], {
      at: `${PAGE}?tab=updates`,
      updatesUnread: 0,
    })
    await screen.findByText('First')
    await waitFor(() => expect(tab(/Updates/)).toHaveAttribute('aria-checked', 'true'))
    await userEvent.click(await screen.findByRole('button', { name: 'Inbox actions' }))
    expect(screen.queryByRole('menuitem', { name: 'Mark all as read' })).not.toBeInTheDocument()
    expect(await screen.findByRole('menuitem', { name: 'Delete all read' })).toBeInTheDocument()
    expect(document.querySelector('[data-unread-dot]')).toBeNull()
  })

  it('has no actions menu on Needs you, where nothing is available', async () => {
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
        expect.stringMatching(/^Needs fixing · Issue reports/),
        expect.stringMatching(/^Needs fixing · Store submissions/),
      ])
      expect(rowTitles()).toEqual([
        'Lucie wants access',
        '#4 Chart is broken',
        'Pack B was blocked',
        'Pack A was blocked',
      ])
    })

    it('puts the true total in the header and a quiet row at the end of the group', async () => {
      mount(adminQueues(), [[]], { admin: true })
      await screen.findByText('Lucie wants access')
      const header = screen.getByRole('heading', {
        level: 2,
        name: /^Needs fixing · Store submissions/,
      })
      expect(header.textContent).toBe('Needs fixing · Store submissions5')
      expect(screen.queryByText('3 store submissions were already waiting')).not.toBeInTheDocument()
      expect(screen.queryByText(/from before the Inbox/)).not.toBeInTheDocument()
      const more = screen.getByRole('link', { name: /3 older store submissions/ })
      expect(more.closest('section')).toHaveAccessibleName('Needs fixing · Store submissions')
      await userEvent.click(more)
      expect(
        await screen.findByRole('region', { name: '3 older store submissions' }),
      ).toBeInTheDocument()
    })

    it('shows a queue that has only a backlog with its total and that one row', async () => {
      mount([backlog('b1', '2 issue reports were already waiting', 'issue_reports')], [[]], {
        admin: true,
      })
      const header = await screen.findByRole('heading', {
        level: 2,
        name: /^Needs fixing · Issue reports/,
      })
      expect(header.textContent).toBe('Needs fixing · Issue reports2')
      const link = screen.getByRole('link', { name: /2 older issue reports/ })
      expect(link.closest('section')).toHaveAccessibleName('Needs fixing · Issue reports')
      expect(rowTitles()).toEqual([])
    })

    it('lays the older-items row out like an item row', async () => {
      mount(adminQueues(), [[]], { admin: true })
      await screen.findByText('Lucie wants access')
      const more = screen.getByRole('link', { name: /3 older store submissions/ })
      expect(more).toHaveTextContent('Waiting since before the Inbox')
      expect(more.querySelector('[data-tile-badge]')).toHaveTextContent('+3')
      expect(more.querySelector('time')).not.toBeNull()
    })

    it('insets the header like a row, with a hairline above every header but the first', async () => {
      mount(adminQueues(), [[]], { admin: true })
      await screen.findByText('Lucie wants access')
      const first = screen.getByRole('button', { name: /^For you/ })
      const later = screen.getByRole('button', { name: /^Needs fixing · Issue reports/ })
      expect(later).toHaveStyle({ height: '28px', borderRadius: '6px', padding: '0 12px' })
      expect(later.querySelector('[data-chevron]')?.getAttribute('width')).toBe('12')
      const sectionOf = (button: HTMLElement) => button.closest('section') as HTMLElement
      expect(sectionOf(first).style.borderTop).toBe('')
      expect(sectionOf(later).style.borderTop).toContain('var(--ds-border)')
      expect(sectionOf(first)).toHaveStyle({ padding: '8px 0' })
      expect(sectionOf(later)).toHaveStyle({ padding: '8px 0' })
      expect(later.closest('h2')?.style.padding).toBe('0px 0px 2px')
      await userEvent.click(later)
      expect(later.closest('h2')?.style.padding).toBe('0px')
    })

    it('keeps the header hover quiet: only the colours change, with no box', async () => {
      mount(adminQueues(), [[]], { admin: true })
      await screen.findByText('Lucie wants access')
      const header = screen.getByRole('button', { name: /^Needs fixing · Issue reports/ })
      expect(header).toHaveStyle({ background: 'transparent', color: 'var(--ds-text-secondary)' })
      await userEvent.hover(header)
      expect(header).toHaveStyle({ background: 'transparent', color: 'var(--ds-text-primary)' })
      expect(header).toHaveStyle({ borderStyle: 'none' })
    })

    it('folds a group from its header, remembers it, and skips it with the arrow keys', async () => {
      mount(adminQueues(), [[]], { admin: true })
      await screen.findByText('Lucie wants access')
      const header = screen.getByRole('button', { name: /^Needs fixing · Store submissions/ })
      expect(header).toHaveAttribute('aria-expanded', 'true')
      await userEvent.click(header)
      expect(header).toHaveAttribute('aria-expanded', 'false')
      expect(screen.queryByText('Pack A was blocked')).not.toBeInTheDocument()
      expect(JSON.parse(window.localStorage.getItem('agnes.inbox.folded') ?? '[]')).toEqual([
        'store_submissions',
      ])
      header.blur()
      await userEvent.keyboard('{ArrowDown}{ArrowDown}{ArrowDown}')
      expect(row('#4 Chart is broken')).toHaveFocus()
      await userEvent.keyboard('{ArrowDown}')
      expect(row('#4 Chart is broken')).toHaveFocus()
      await userEvent.keyboard('{Enter}')
      header.focus()
      await userEvent.keyboard('{Enter}')
      expect(header).toHaveAttribute('aria-expanded', 'true')
      expect(await screen.findByText('Pack A was blocked')).toBeInTheDocument()
    })

    it('starts with the groups folded that were folded before', async () => {
      window.localStorage.setItem('agnes.inbox.folded', JSON.stringify(['issue_reports']))
      mount(adminQueues(), [[]], { admin: true })
      await screen.findByText('Lucie wants access')
      expect(screen.queryByText('#4 Chart is broken')).not.toBeInTheDocument()
      expect(screen.getByRole('button', { name: /^Needs fixing · Issue reports/ })).toHaveAttribute(
        'aria-expanded',
        'false',
      )
    })

    it('shows a non-admin a flat list without headers', async () => {
      mount([request('r1', 'Lucie wants access')], [[]])
      await screen.findByText('Lucie wants access')
      expect(screen.queryAllByRole('heading', { level: 2 })).toEqual([])
    })

    it('groups Updates by day by default, for an admin too', async () => {
      mount([], [[item('m1', 'First')]], { admin: true, at: `${PAGE}?tab=updates` })
      await screen.findByText('First')
      expect(
        screen.getAllByRole('heading', { level: 2 }).map((heading) => heading.textContent),
      ).toEqual(['Today1'])
    })

    it('shows the backlog as a normal row when grouping by day', async () => {
      window.localStorage.setItem(
        'agnes.inbox.display.needs_you',
        JSON.stringify({ ordering: 'newest', grouping: 'day', unreadFirst: false }),
      )
      mount([backlog('b1', '3 store submissions were already waiting')], [[]], { admin: true })
      expect(await screen.findByText('3 store submissions were already waiting')).toBeVisible()
    })
  })

  describe('rows', () => {
    it('puts live data on hold under the blocked mark, with an On hold tooltip label', async () => {
      mount(
        [item('c1', 'Q3 plan', { kind: 'artifact_code_review', needs_you: true, read_at: read })],
        [[]],
      )
      await screen.findByText('Q3 plan')
      const mark = row('Q3 plan').querySelector('[data-status]')!
      expect(mark.getAttribute('data-status')).toBe('blocked')
      expect(mark.textContent).toBe('On hold')
    })

    it('marks handled, waiting and expiring rows, and nothing else', async () => {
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
      expect(status('Pack A was blocked')).toBe('review')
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
      const unread = (title: string) => row(title).textContent?.startsWith('Unread:') ?? false
      expect(unread('Unread mention')).toBe(true)
      expect(unread('Read mention')).toBe(false)
      expect(unread('Handled elsewhere')).toBe(false)
      expect(quiet(row('Unread mention'))).toBe(false)
      expect(quiet(row('Read mention'))).toBe(true)
      expect(quiet(row('Handled elsewhere'))).toBe(true)
      expect(row('Handled elsewhere').querySelector('[data-kind-tile]')).toHaveAttribute(
        'data-dimmed',
      )
      expect(row('Read mention').querySelector('[data-kind-tile]')).not.toHaveAttribute(
        'data-dimmed',
      )
      expect(row('Unread mention').querySelector('[data-new-dot]')).toBeNull()
    })

    it('greys a read Needs you row and bolds an unread one, with the second line following', async () => {
      mount(
        [
          request('r1', 'Lucie wants access', { read_at: '2026-10-07T08:00:00Z' }),
          request('r2', 'Marek wants access', { read_at: null }),
        ],
        [[]],
      )
      await screen.findByText('Lucie wants access')
      expect(quiet(row('Lucie wants access'))).toBe(true)
      expect(quiet(row('Marek wants access'))).toBe(false)
      expect(row('Lucie wants access').querySelector('.list-row__sub')).toHaveTextContent(
        'You own this artifact',
      )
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
    it('counts only the admin’s own items and points at Needs fixing', async () => {
      mount(
        [
          request('r1', 'Lucie wants access', { read_at: '2026-10-07T08:00:00Z' }),
          queue('q1', 'Pack A was blocked'),
          queue('q2', 'Pack B was blocked'),
        ],
        [[]],
        { admin: true },
      )
      expect(await screen.findByText('1 needs you')).toBeInTheDocument()
      expect(
        screen.getByText(
          'Needs fixing is shared with other admins and doesn’t count toward your number.',
        ),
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
      expect(await screen.findByText('2 unread updates')).toBeInTheDocument()
    })

    it('asks for a pick when no update is unread', async () => {
      mount([], [[item('m1', 'First', { read_at: '2026-10-07T08:00:00Z' })]], {
        at: `${PAGE}?tab=updates`,
        updatesUnread: 0,
      })
      expect(await screen.findByText('Pick an update to see it here')).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /need you/ })).not.toBeInTheDocument()
    })
  })

  it('offers a link to Needs you from an empty Updates', async () => {
    const router = mount(
      [request('r1', 'Lucie wants access')],
      [[item('m1', 'Old news', { read_at: read })]],
      { at: `${PAGE}?tab=updates`, updatesUnread: 0 },
    )
    expect(await screen.findByText('Pick an update to see it here')).toBeInTheDocument()
    await userEvent.click(await screen.findByRole('button', { name: '1 needs you' }))
    await waitFor(() => expect(router.state.location.search).toEqual({ tab: 'needs_you' }))
  })

  it('opens on Updates when nothing needs you and updates are waiting', async () => {
    mount([], [[item('n1', 'First')]])
    expect(await screen.findByText('2 unread updates')).toBeInTheDocument()
    expect(screen.queryByText('Nothing needs you right now')).not.toBeInTheDocument()
  })

  it('keeps Needs you when the address asks for it, even if it is empty', async () => {
    mount([], [[item('n1', 'First')]], { at: `${PAGE}?tab=needs_you` })
    expect(await screen.findByText('Nothing needs you right now')).toBeInTheDocument()
  })

  it('lists the agents that need you, like Home, and counts them in Needs you', async () => {
    serveFailedAgent()
    mount([request('r1', 'Lucie wants access')], [[]])
    expect(await screen.findByRole('region', { name: 'Agents' })).toBeInTheDocument()
    expect(screen.getByText('Pipeline digest')).toBeInTheDocument()
    expect(await screen.findByText('2 need you')).toBeInTheDocument()
    await waitFor(() => expect(synced.at(-1)).toMatchObject({ needs_you: 2, updates_unread: 2 }))
  })

  it('walks the agents that need you with the arrow keys and opens one with Enter', async () => {
    const go = vi.spyOn(handoff, 'go').mockImplementation(() => {})
    serveFailedAgent()
    mount([request('r1', 'Lucie wants access', { read_at: read })], [[]])
    const agents = await screen.findByRole('region', { name: 'Agents' })
    const agentRow = agents.querySelector<HTMLElement>('[data-inbox-lead]')
    expect(agentRow).not.toBeNull()
    await userEvent.keyboard('{ArrowDown}')
    expect(agentRow).toHaveFocus()
    await userEvent.keyboard('{ArrowDown}')
    expect(row('Lucie wants access')).toHaveFocus()
    await userEvent.keyboard('{ArrowUp}')
    expect(agentRow).toHaveFocus()
    await userEvent.keyboard('{Enter}')
    expect(go).toHaveBeenCalledWith(agentRow?.dataset.inboxLead)
    go.mockRestore()
  })

  it('shows the loading placeholder while the list loads, with the toolbar in place', async () => {
    handlers.set(`GET ${LIST}`, () => new Promise<Response>(() => undefined))
    mount([], [])
    await waitFor(() =>
      expect(
        document.querySelector('[data-list-skeleton] [data-state-kind="loading"]'),
      ).not.toBeNull(),
    )
    expect(screen.getByRole('button', { name: 'Filter' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Display' })).toBeInTheDocument()
    expect(screen.queryByText(/Loading what needs you/)).not.toBeInTheDocument()
  })

  it('does not offer the older-items summary as a type to filter by', async () => {
    mount(
      [
        queue('q1', 'Pack A was blocked'),
        backlog('b1', '3 store submissions were already waiting'),
        request('r1', 'Lucie wants access', { read_at: read }),
      ],
      [[]],
      { admin: true },
    )
    await screen.findByText('Lucie wants access')
    await userEvent.click(screen.getByRole('button', { name: 'Filter' }))
    const menu = await screen.findByRole('menu', { name: 'Filter the Inbox' })
    expect(within(menu).getByText('Store submission')).toBeInTheDocument()
    expect(within(menu).queryByText('Admin queue')).not.toBeInTheDocument()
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

  it('tells the server again when new work arrives while the page is open', async () => {
    let fresh = 1
    handlers.set('POST /api/notifications/seen', () => {
      fresh = 0
      return new Response(null, { status: 204 })
    })
    countOverride = () => ({ count: 0, needs_you: 1, needs_you_new: fresh, updates_unread: 0 })
    mount([queue('q1', '3 submissions need review', { read_at: null })], [[]], { admin: true })
    await screen.findByText('3 submissions need review')
    await waitFor(() => expect(posts().filter((p) => p.endsWith('/seen'))).toHaveLength(1))
    const countCalls = () => calls.filter((c) => c.path === COUNT).length
    const before = countCalls()
    document.dispatchEvent(new Event('visibilitychange'))
    await waitFor(() => expect(countCalls()).toBeGreaterThan(before))
    await new Promise((resolve) => setTimeout(resolve, 50))
    fresh = 2
    document.dispatchEvent(new Event('visibilitychange'))
    await waitFor(() => expect(posts().filter((p) => p.endsWith('/seen'))).toHaveLength(2))
  })

  it('does not tell the server about Needs you while you are on Updates, but does once you open it', async () => {
    handlers.set('POST /api/notifications/seen', () => new Response(null, { status: 204 }))
    mount([request('r1', 'Lucie wants access')], [[item('m1', 'First', { read_at: read })]], {
      at: `${PAGE}?tab=updates`,
      needsYouNew: 1,
    })
    await screen.findByText('First')
    await new Promise((resolve) => setTimeout(resolve, 100))
    expect(posts()).toEqual([])
    await userEvent.click(tab(/Needs you/))
    await waitFor(() => expect(posts()).toContain('/api/notifications/seen'))
  })

  it('posts once more when something arrived in between, and then stops', async () => {
    handlers.set('POST /api/notifications/seen', () => new Response(null, { status: 204 }))
    countOverride = () => ({ count: 0, needs_you: 1, needs_you_new: 1, updates_unread: 0 })
    mount([request('r1', 'Lucie wants access')], [[]])
    await screen.findByText('Lucie wants access')
    await waitFor(() => expect(posts().filter((p) => p.endsWith('/seen'))).toHaveLength(2))
    await new Promise((resolve) => setTimeout(resolve, 150))
    expect(posts().filter((p) => p.endsWith('/seen'))).toHaveLength(2)
  })

  it('re-syncs the bell when the tab becomes visible again', async () => {
    mount([], [[item('n1', 'First')]], { at: `${PAGE}?tab=needs_you` })
    await screen.findByText('Nothing needs you right now')
    synced.length = 0
    document.dispatchEvent(new Event('visibilitychange'))
    await waitFor(() => expect(synced.length).toBeGreaterThan(0))
  })

  it('on a wide screen keeps the list beside the open item, and Back is not offered', async () => {
    const router = mount(
      [request('r1', 'Lucie wants access', { read_at: '2026-10-07T08:00:00Z' })],
      [[]],
    )
    expect(await screen.findByText('1 needs you')).toBeInTheDocument()
    await userEvent.click(await screenFindRow('Lucie wants access'))
    expect(await screen.findByRole('region', { name: 'Lucie wants access' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: 'Inbox' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Back' })).not.toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(router.state.location.search).toEqual({}))
    expect(await screen.findByText('1 needs you')).toBeInTheDocument()
  })

  it('on a tablet shows the list, then the item full screen with Back', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === SPLIT_QUERY,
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
    expect(screen.getAllByRole('heading', { level: 1 }).map((h) => h.textContent)).toEqual([
      'Lucie wants access',
    ])
    await userEvent.click(screen.getByRole('button', { name: 'Back' }))
    await waitFor(() => expect(router.state.location.search).toEqual({}))
    expect(await screen.findByRole('heading', { level: 1, name: 'Inbox' })).toBeInTheDocument()
  })
})

const wrap = (id: string) => document.querySelector<HTMLElement>(`[data-row-wrap="${id}"]`)!
const read = '2026-10-07T08:00:00Z'

describe('Inbox display per tab', () => {
  it('groups Needs you into sections and Updates by day by default', async () => {
    mount([request('r1', 'Lucie wants access', { read_at: read })], [[item('m1', 'First')]], {
      admin: true,
    })
    await screen.findByText('Lucie wants access')
    expect(screen.getByRole('heading', { level: 2, name: /^For you/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Display' })).toBeInTheDocument()
    await userEvent.click(tab(/Updates/))
    expect(await screen.findByRole('heading', { level: 2, name: /^Today/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Display' })).toBeInTheDocument()
  })

  it('stores each tab separately and compares with that tab’s own default', async () => {
    mount([request('r1', 'Lucie wants access', { read_at: read })], [[item('m1', 'First')]])
    await screen.findByText('Lucie wants access')
    await userEvent.click(tab(/Updates/))
    await screen.findByText('First')
    await userEvent.click(screen.getByRole('button', { name: 'Display' }))
    await userEvent.click(screen.getByRole('switch', { name: 'Show unread first' }))
    await waitFor(() =>
      expect(
        JSON.parse(window.localStorage.getItem('agnes.inbox.display.updates') ?? '{}'),
      ).toEqual({ ordering: 'newest', grouping: 'day', unreadFirst: true }),
    )
    expect(window.localStorage.getItem('agnes.inbox.display.needs_you')).toBeNull()
    await userEvent.keyboard('{Escape}')
    await userEvent.click(tab(/Needs you/))
    expect(await screen.findByRole('button', { name: 'Display' })).toBeInTheDocument()
  })

  it('renders the Display popover inside the themed portal and keeps focus off the first field', async () => {
    const portal = document.createElement('div')
    portal.setAttribute('data-agnes-spa-portal', '')
    document.body.appendChild(portal)
    mount([request('r1', 'Lucie wants access', { read_at: read })], [[]])
    await screen.findByText('Lucie wants access')
    await userEvent.click(screen.getByRole('button', { name: 'Display' }))
    const toggle = await screen.findByRole('switch', { name: 'Show unread first' })
    expect(toggle.closest('[data-agnes-spa-portal]')).toBe(portal)
    expect(screen.getByRole('combobox', { name: 'Ordering' })).not.toHaveFocus()
    await userEvent.tab()
    expect(screen.getByRole('combobox', { name: 'Ordering' })).toHaveFocus()
  })

  it('does not offer Sections on Updates', async () => {
    mount([], [[item('m1', 'First')]], { at: `${PAGE}?tab=updates` })
    await screen.findByText('First')
    await userEvent.click(screen.getByRole('button', { name: /^Display/ }))
    await userEvent.click(screen.getByRole('combobox', { name: 'Grouping' }))
    expect(screen.queryByRole('option', { name: 'Sections' })).not.toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Day' })).toBeInTheDocument()
  })

  it('moves the old single setting to Needs you', async () => {
    window.localStorage.setItem(
      'agnes.inbox.display',
      JSON.stringify({ ordering: 'oldest', grouping: 'type', unreadFirst: false }),
    )
    mount([request('r1', 'Lucie wants access', { read_at: read })], [[]])
    expect(
      await screen.findByRole('heading', { level: 2, name: /^Access request/ }),
    ).toBeInTheDocument()
    expect(window.localStorage.getItem('agnes.inbox.display')).toBeNull()
    expect(
      JSON.parse(window.localStorage.getItem('agnes.inbox.display.needs_you') ?? '{}'),
    ).toEqual({
      ordering: 'oldest',
      grouping: 'type',
      unreadFirst: false,
    })
  })
})

describe('Inbox status marks', () => {
  it('names each mark in words', async () => {
    mount(
      [
        queue('q1', 'Pack A was blocked', { read_at: null }),
        item('e1', 'Q3 plan', { kind: 'artifact_expiry', needs_you: true, read_at: read }),
      ],
      [[item('h1', 'Petr wanted access', { read_at: read, resolved_at: '2026-10-06T00:00:00Z' })]],
      { admin: true },
    )
    await screen.findByText('Q3 plan')
    const label = (id: string) => wrap(id).querySelector('[data-status]')?.textContent
    expect(label('q1')).toBe('Waiting for admin')
    expect(label('e1')).toBe('Expires soon')
    await userEvent.click(tab(/Updates/))
    await screen.findByText('Petr wanted access')
    expect(label('h1')).toBe('Handled')
  })
})

describe('Inbox header', () => {
  const mountUpdates = () =>
    mount([], [[item('m1', 'First', { read_at: read }), item('m2', 'Second')]], {
      at: `${PAGE}?tab=updates`,
    })

  it('shows the title with the actions menu right after it', async () => {
    mountUpdates()
    await screen.findByText('First')
    const first = document.querySelector<HTMLElement>('[data-list-header]')!
    const title = within(first).getByRole('heading', { level: 1, name: 'Inbox' })
    expect(title.style.clip).toBe('')
    const actions = within(first).getByRole('button', { name: 'Inbox actions' })
    expect(title.nextElementSibling).toBe(actions)
    expect(first).not.toHaveAttribute('data-phone')
  })

  it('keeps only Filter and Display on the right', async () => {
    mountUpdates()
    await screen.findByText('First')
    const right = document.querySelector<HTMLElement>('[data-header-actions]')!
    expect(
      within(right)
        .getAllByRole('button')
        .map((b) => b.getAttribute('aria-label')),
    ).toEqual(['Filter', 'Display'])
    expect(screen.queryByRole('button', { name: 'Mark all as read' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete all read' })).not.toBeInTheDocument()
  })

  it('puts the sections in their own row, one Tab stop with arrow keys between them', async () => {
    mountUpdates()
    await screen.findByText('First')
    const first = document.querySelector<HTMLElement>('[data-list-header]')!
    const second = document.querySelector<HTMLElement>('[data-list-tabs]')!
    expect(first).not.toContainElement(second)
    expect(first.nextElementSibling).toBe(second)
    expect(within(second).getByRole('radiogroup', { name: 'Inbox sections' })).toBeInTheDocument()
    expect(within(second).getAllByRole('radio')).toHaveLength(2)
    tab(/Updates/).focus()
    await userEvent.keyboard('{ArrowLeft}')
    expect(tab(/Needs you/)).toHaveFocus()
    await userEvent.keyboard(' ')
    expect(tab(/Needs you/)).toHaveAttribute('aria-checked', 'true')
  })

  it('opens the menu with the actions that apply, a separator between, and keyboard access', async () => {
    mountUpdates()
    await screen.findByText('First')
    const trigger = screen.getByRole('button', { name: 'Inbox actions' })
    trigger.focus()
    await userEvent.keyboard('{Enter}')
    const items = await screen.findAllByRole('menuitem')
    expect(items.map((entry) => entry.textContent)).toEqual(['Mark all as read', 'Delete all read'])
    expect(screen.getByRole('separator')).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument())
  })

  it('renders the menu inside the themed portal when there is one', async () => {
    const portal = document.createElement('div')
    portal.setAttribute('data-agnes-spa-portal', '')
    document.body.appendChild(portal)
    mountUpdates()
    await screen.findByText('First')
    await userEvent.click(screen.getByRole('button', { name: 'Inbox actions' }))
    expect((await screen.findByRole('menu')).closest('[data-agnes-spa-portal]')).toBe(portal)
  })
})

async function chooseAction(name: string) {
  await userEvent.click(await screen.findByRole('button', { name: 'Inbox actions' }))
  await userEvent.click(await screen.findByRole('menuitem', { name }))
}

describe('Inbox keys and dialogs', () => {
  it('works with the page’s hidden dialogs in the document', async () => {
    expect(document.getElementById('issue-dialog')).not.toBeNull()
    const router = mount(
      [
        request('r1', 'First request', { read_at: read }),
        request('r2', 'Second request', { read_at: read }),
      ],
      [[]],
    )
    await screen.findByText('First request')
    await userEvent.keyboard('{ArrowDown}')
    expect(row('First request')).toHaveFocus()
    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(router.state.location.search).toEqual({ item: 'r1' }))
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(router.state.location.search).toEqual({}))
  })

  it('stops while a dialog is actually shown', async () => {
    mount([request('r1', 'First request', { read_at: read })], [[]])
    await screen.findByText('First request')
    const dialog = document.getElementById('issue-dialog')!
    dialog.style.display = 'flex'
    await userEvent.keyboard('{ArrowDown}')
    expect(row('First request')).not.toHaveFocus()
    dialog.style.display = 'none'
    await userEvent.keyboard('{ArrowDown}')
    expect(row('First request')).toHaveFocus()
  })

  it('treats hidden, aria-hidden and closed dialogs as not open', () => {
    const host = document.createElement('div')
    host.innerHTML =
      '<div role="dialog" hidden></div><div role="dialog" aria-hidden="true"></div><div role="dialog" data-state="closed"></div><dialog></dialog><div hidden><div role="alertdialog"></div></div>'
    expect(hasOpenDialog(host)).toBe(false)
    host.insertAdjacentHTML('beforeend', '<div role="alertdialog"></div>')
    document.body.appendChild(host)
    expect(hasOpenDialog(host)).toBe(true)
    host.remove()
  })
})

describe('Inbox catches up after you act', () => {
  const listCalls = () => calls.filter((c) => c.path === LIST).length

  it('refreshes the lists and counts after any successful mutation elsewhere', async () => {
    mount([request('r1', 'Lucie wants access', { read_at: read })], [[]])
    await screen.findByText('Lucie wants access')
    const before = listCalls()
    await act(async () => {
      await new MutationObserver(lastClient!, { mutationFn: async () => 'ok' }).mutate()
    })
    await waitFor(() => expect(listCalls()).toBeGreaterThan(before))
  })

  it('keeps an open item in place when it is handled, and moves it to Updates once you move on', async () => {
    const waiting = [
      request('r0', 'First request', { read_at: read }),
      request('r1', 'Second request', { read_at: read }),
      request('r2', 'Third request', { read_at: read }),
    ]
    let handled = false
    handlers.set(`GET ${LIST}`, (req) => {
      const section = new URL(req.url).searchParams.get('section')
      if (section === 'needs_you')
        return json({ items: handled ? [waiting[0], waiting[2]] : waiting, next_cursor: null })
      return json({
        items: handled
          ? [
              {
                ...waiting[1],
                needs_you: false,
                resolved_at: '2026-10-07T12:00:00Z',
                resolution: 'Approved by you',
              },
            ]
          : [],
        next_cursor: null,
      })
    })
    mount([], [], { at: `${PAGE}?item=r1` })
    await screen.findByRole('region', { name: 'Second request' })
    expect(rowTitles()).toEqual(['First request', 'Second request', 'Third request'])
    noteHandled('Applied: Ada now reports to Bo.')
    handled = true
    await act(async () => {
      await new MutationObserver(lastClient!, { mutationFn: async () => 'ok' }).mutate()
    })
    await toastShown('Handled · moved to Updates', 'success')
    expect(shownToasts()).toHaveLength(1)
    expect(document.body).toHaveTextContent('Applied: Ada now reports to Bo.')
    expect(rowTitles()).toEqual(['First request', 'Second request', 'Third request'])
    const pinned = document.querySelector<HTMLElement>('[data-inbox-row="r1"]')!
    expect(pinned).toHaveTextContent('Approved by you')
    expect(pinned.querySelector('[data-status="handled"]')).not.toBeNull()
    expect(screen.getByRole('region', { name: 'Second request' })).toBeInTheDocument()
    await userEvent.click(screen.getByText('Third request'))
    await waitFor(() => expect(rowTitles()).toEqual(['First request', 'Third request']))
  })
})

describe('Inbox when the page is no longer available', () => {
  const supportReply = (url: string) =>
    item('s1', 'Support replied', { kind: 'issue_support_reply', url, read_at: read })

  it('does not treat a 403 from a query inside a page that still renders as lost access', async () => {
    handlers.set('GET /api/issues/mine', () => json({ detail: 'Wallet grant required' }, 403))
    mount([], [[supportReply('/me/issues')]], { at: `${PAGE}?tab=updates&item=s1` })
    const region = await screen.findByRole('region', { name: 'Support replied' })
    await waitFor(() => expect(region.querySelector('.index-page')).not.toBeNull())
    await waitFor(() => expect(calls.some((c) => c.path === '/api/issues/mine')).toBe(true))
    await new Promise((resolve) => setTimeout(resolve, 100))
    expect(region.querySelector('[data-pane-unavailable]')).toBeNull()
    expect(within(region).getByRole('link', { name: /Open full page/ })).toBeInTheDocument()
  })
})

describe('Inbox empty states', () => {
  it('shows one centred empty state in the list and a blank pane without hints', async () => {
    mount([], [[]])
    expect(await screen.findByText('Nothing needs you right now')).toBeInTheDocument()
    expect(document.querySelector('[data-list-empty]')).not.toBeNull()
    expect(screen.queryByText('move')).not.toBeInTheDocument()
    expect(screen.queryAllByText('Nothing needs you right now')).toHaveLength(1)
  })

  it('explains Updates in muted text when there are none', async () => {
    mount([], [[]], { at: `${PAGE}?tab=updates` })
    expect(await screen.findByText('No updates yet')).toBeInTheDocument()
    expect(screen.getByText(/When someone mentions you/)).toBeInTheDocument()
    expect(screen.queryByText('move')).not.toBeInTheDocument()
  })

  it('shows the keyboard hints once there is an item', async () => {
    mount([request('r1', 'Lucie wants access', { read_at: read })], [[]])
    await screen.findByText('Lucie wants access')
    expect(await screen.findByText('move')).toBeInTheDocument()
  })
})

describe('Inbox requests on load', () => {
  it('fetches each list once and the count once, even when the page is focused right away', async () => {
    inboxTiming.staleMs = 3000
    mount(
      [request('r1', 'Lucie wants access', { read_at: read })],
      [[item('m1', 'First', { read_at: read })]],
    )
    await screen.findByText('Lucie wants access')
    await waitFor(() => expect(tab(/Updates/).textContent).toContain('2'))
    window.dispatchEvent(new Event('pageshow'))
    window.dispatchEvent(new Event('focus'))
    await new Promise((resolve) => setTimeout(resolve, 100))
    const lists = calls
      .filter((c) => c.path === LIST)
      .map((c) => new URL(`http://x${c.path}${c.search}`).searchParams.get('section'))
    expect(lists.filter((section) => section === 'needs_you')).toHaveLength(1)
    expect(lists.filter((section) => section === 'updates')).toHaveLength(1)
    expect(calls.filter((c) => c.path === COUNT)).toHaveLength(1)
  })
})

describe('Inbox refreshes after changes', () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }))
  afterEach(() => vi.useRealTimers())

  const listCalls = () => calls.filter((c) => c.path === LIST).length

  it('coalesces a burst of mutations into one refresh', async () => {
    mount([request('r1', 'Lucie wants access', { read_at: read })], [[]])
    await screen.findByText('Lucie wants access')
    await act(() => vi.advanceTimersByTimeAsync(50))
    const before = listCalls()
    await act(async () => {
      for (let i = 0; i < 5; i += 1)
        await new MutationObserver(lastClient!, { mutationFn: async () => i }).mutate()
    })
    expect(listCalls()).toBe(before)
    await waitFor(() => expect(listCalls()).toBe(before + 2))
    await act(() => vi.advanceTimersByTimeAsync(600))
    expect(listCalls()).toBe(before + 2)
  })

  it('stops refreshing once the Inbox is gone', async () => {
    mount([request('r1', 'Lucie wants access', { read_at: read })], [[]])
    await screen.findByText('Lucie wants access')
    const client = lastClient!
    await act(async () => {
      await new MutationObserver(client, { mutationFn: async () => 1 }).mutate()
    })
    cleanup()
    const before = listCalls()
    await new MutationObserver(client, { mutationFn: async () => 2 }).mutate()
    await act(() => vi.advanceTimersByTimeAsync(600))
    expect(listCalls()).toBe(before)
  })
})

describe('Inbox row actions', () => {
  afterEach(() => vi.useRealTimers())

  const menuNames = () => screen.getAllByRole('menuitem').map((entry) => entry.textContent)

  it('opens a menu at the pointer on right-click, without Delete on Needs you', async () => {
    mount([request('r1', 'Lucie wants access', { read_at: read })], [[]])
    await screen.findByText('Lucie wants access')
    fireEvent.contextMenu(wrap('r1'), { clientX: 120, clientY: 90 })
    await screen.findByRole('menu')
    expect(menuNames()).toEqual([
      expect.stringMatching(/^Mark as unread/),
      expect.stringMatching(/^Open full page/),
      expect.stringMatching(/^Copy link/),
    ])
  })

  it('adds Delete to the menu on Updates and says Mark as read for an unread item', async () => {
    mount([], [[item('m1', 'First')]], { at: `${PAGE}?tab=updates` })
    await screen.findByText('First')
    fireEvent.contextMenu(wrap('m1'), { clientX: 120, clientY: 90 })
    await screen.findByRole('menu')
    expect(menuNames()).toEqual([
      expect.stringMatching(/^Mark as read/),
      expect.stringMatching(/^Open full page/),
      expect.stringMatching(/^Copy link/),
      expect.stringMatching(/^Delete/),
    ])
  })

  it('shows a ··· button on hover that opens the same menu', async () => {
    mount([], [[item('m1', 'First', { read_at: read })]], { at: `${PAGE}?tab=updates` })
    await screen.findByText('First')
    await userEvent.hover(wrap('m1'))
    await userEvent.click(await screen.findByRole('button', { name: 'More actions' }))
    expect(await screen.findByRole('menu')).toBeInTheDocument()
  })

  it('says how long ago an old item arrived, with the exact time on hover', async () => {
    const old = new Date(Date.now() - 21 * 24 * 60 * 60 * 1000).toISOString()
    mount([], [[item('m1', 'Old news', { created_at: old })]], { at: `${PAGE}?tab=updates` })
    await screen.findByText('Old news')
    const time = wrap('m1').querySelector('time')!
    expect(time.textContent).toMatch(/weeks ago/)
    expect(time.getAttribute('title')).toMatch(/UTC/)
  })

  it('gives a Needs you row its own verb, which opens the item', async () => {
    mount([request('r1', 'Lucie wants access', { read_at: read })], [[]])
    await screen.findByText('Lucie wants access')
    expect(wrap('r1').querySelector('.list-row')).not.toHaveAttribute('data-action-reveal')
    await userEvent.click(screen.getByRole('button', { name: 'Review: Lucie wants access' }))
    await waitFor(() =>
      expect(wrap('r1').querySelector('.list-row')).toHaveAttribute('data-selected'),
    )
  })

  it('marks a read item unread, and an unread item read, through the menu', async () => {
    handlers.set('POST /api/notifications/r1/unread', () => json({ id: 'r1', read: false }))
    handlers.set('POST /api/notifications/m1/read', () => json({ id: 'm1', read: true }))
    mount([request('r1', 'Lucie wants access', { read_at: read })], [[item('m1', 'First')]])
    await screen.findByText('Lucie wants access')
    fireEvent.contextMenu(wrap('r1'))
    await userEvent.click(await screen.findByRole('menuitem', { name: /Mark as unread/ }))
    await waitFor(() => expect(posts()).toContain('/api/notifications/r1/unread'))
    await userEvent.click(tab(/Updates/))
    await screen.findByText('First')
    fireEvent.contextMenu(wrap('m1'))
    await userEvent.click(await screen.findByRole('menuitem', { name: /Mark as read/ }))
    await waitFor(() => expect(posts()).toContain('/api/notifications/m1/read'))
  })

  it('copies the absolute link of the item, or of the Inbox row when it has no page', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { ...window.navigator, clipboard: { writeText } })
    mount(
      [request('r1', 'Lucie wants access', { read_at: read })],
      [[item('m1', 'No page', { url: null, read_at: read })]],
    )
    await screen.findByText('Lucie wants access')
    fireEvent.contextMenu(wrap('r1'))
    await userEvent.click(await screen.findByRole('menuitem', { name: /Copy link/ }))
    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith(
        `${window.location.origin}/artifacts/a1#access-requests`,
      ),
    )
    await toastShown('Link copied', 'success')
    await userEvent.click(tab(/Updates/))
    await screen.findByText('No page')
    fireEvent.contextMenu(wrap('m1'))
    expect(screen.queryByRole('menuitem', { name: /Open full page/ })).not.toBeInTheDocument()
    await userEvent.click(await screen.findByRole('menuitem', { name: /Copy link/ }))
    await waitFor(() =>
      expect(writeText).toHaveBeenLastCalledWith(`${window.location.origin}/inbox?item=m1`),
    )
  })

  it('toggles read with U, opens the page with O, and ignores Delete on Needs you', async () => {
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign, origin: 'http://localhost' })
    handlers.set('POST /api/notifications/r1/unread', () => json({ id: 'r1', read: false }))
    mount([request('r1', 'Lucie wants access', { read_at: read })], [[]])
    await screen.findByText('Lucie wants access')
    await userEvent.keyboard('{ArrowDown}')
    expect(row('Lucie wants access')).toHaveFocus()
    await userEvent.keyboard('u')
    await waitFor(() => expect(posts()).toContain('/api/notifications/r1/unread'))
    await userEvent.keyboard('{Delete}')
    expect(calls.filter((c) => c.method === 'DELETE')).toEqual([])
    handlers.set('POST /api/notifications/r1/read', () => json({ id: 'r1', read: true }))
    await userEvent.keyboard('o')
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/artifacts/a1#access-requests'))
  })

  it('does not act on U, O or Delete while typing in a field', async () => {
    mount([], [[item('m1', 'First', { read_at: read })]], { at: `${PAGE}?tab=updates` })
    await screen.findByText('First')
    const input = document.createElement('input')
    document.body.appendChild(input)
    input.focus()
    await userEvent.keyboard('u{Delete}o')
    expect(calls.filter((c) => c.method !== 'GET')).toEqual([])
  })

  describe('Delete', () => {
    beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }))

    it('hides the row at once, offers Undo, and calls the API only after the window', async () => {
      handlers.set('DELETE /api/notifications/m1', () => new Response(null, { status: 204 }))
      mount([], [[item('m1', 'First', { read_at: read })]], { at: `${PAGE}?tab=updates` })
      await screen.findByText('First')
      await userEvent.keyboard('{ArrowDown}')
      await userEvent.keyboard('{Delete}')
      expect(screen.queryByText('First')).not.toBeInTheDocument()
      await toastShown('Deleted')
      expect(toastAction('Deleted', 'Undo')).toBeInTheDocument()
      await act(async () => vi.advanceTimersByTime(4900))
      expect(calls.filter((c) => c.method === 'DELETE')).toEqual([])
      await act(async () => vi.advanceTimersByTime(200))
      await waitFor(() =>
        expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual([
          '/api/notifications/m1',
        ]),
      )
    })

    it('drops the Updates count as soon as the row hides, and restores it on Undo', async () => {
      mount([], [[item('m1', 'First'), item('m2', 'Second')]], {
        at: `${PAGE}?tab=updates`,
        updatesUnread: 2,
      })
      await screen.findByText('First')
      await waitFor(() => expect(tab(/Updates/).textContent).toContain('2'))
      await userEvent.keyboard('{ArrowDown}')
      await userEvent.keyboard('{Delete}')
      expect(screen.queryByText('First')).not.toBeInTheDocument()
      await waitFor(() => expect(tab(/Updates/).textContent).toContain('1'))
      await toastShown('Deleted')
      clickToastAction('Deleted', 'Undo')
      await waitFor(() => expect(tab(/Updates/).textContent).toContain('2'))
    })

    it('brings the row back and never calls the API when Undo is used', async () => {
      mount([], [[item('m1', 'First', { read_at: read })]], { at: `${PAGE}?tab=updates` })
      await screen.findByText('First')
      await userEvent.keyboard('{ArrowDown}')
      await userEvent.keyboard('{Delete}')
      expect(screen.queryByText('First')).not.toBeInTheDocument()
      await toastShown('Deleted')
      clickToastAction('Deleted', 'Undo')
      expect(await screen.findByText('First')).toBeInTheDocument()
      await act(async () => vi.advanceTimersByTime(6000))
      expect(calls.filter((c) => c.method === 'DELETE')).toEqual([])
    })

    it('commits the delete when the page is left, and takes the dead Undo off the screen', async () => {
      handlers.set('DELETE /api/notifications/m1', () => new Response(null, { status: 204 }))
      mount([], [[item('m1', 'First', { read_at: read })]], { at: `${PAGE}?tab=updates` })
      await screen.findByText('First')
      await userEvent.keyboard('{ArrowDown}')
      await userEvent.keyboard('{Delete}')
      await toastShown('Deleted')
      expect(calls.filter((c) => c.method === 'DELETE')).toEqual([])
      cleanup()
      await waitFor(() =>
        expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual([
          '/api/notifications/m1',
        ]),
      )
      await waitFor(() => expect(shownToastTexts()).not.toContain('Deleted'))
    })

    it('sends the delete with keepalive when the tab is closed', async () => {
      const keepalive: boolean[] = []
      handlers.set('DELETE /api/notifications/m1', (req) => {
        keepalive.push(req.keepalive)
        return new Response(null, { status: 204 })
      })
      mount([], [[item('m1', 'First', { read_at: read })]], { at: `${PAGE}?tab=updates` })
      await screen.findByText('First')
      await userEvent.keyboard('{ArrowDown}')
      await userEvent.keyboard('{Delete}')
      window.dispatchEvent(new Event('pagehide'))
      await waitFor(() => expect(keepalive).toEqual([true]))
    })

    it('treats a 404 on the delete as already gone, with no error toast', async () => {
      handlers.set('DELETE /api/notifications/m1', () =>
        json({ detail: 'notification_not_found' }, 404),
      )
      mount([], [[item('m1', 'First', { read_at: read })]], { at: `${PAGE}?tab=updates` })
      await screen.findByText('First')
      await userEvent.keyboard('{ArrowDown}')
      await userEvent.keyboard('{Delete}')
      await act(async () => vi.advanceTimersByTime(5100))
      await waitFor(() =>
        expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual([
          '/api/notifications/m1',
        ]),
      )
      await act(async () => vi.advanceTimersByTime(100))
      expect(shownToasts().filter((t) => t.kind === 'error')).toEqual([])
    })

    it('shows the server’s sentence in a toast when the delete is refused', async () => {
      handlers.set('DELETE /api/notifications/m1', () =>
        json({ detail: 'This still needs you, so it cannot be deleted until it is handled.' }, 409),
      )
      mount([], [[item('m1', 'First', { read_at: read })]], { at: `${PAGE}?tab=updates` })
      await screen.findByText('First')
      await userEvent.keyboard('{ArrowDown}')
      await userEvent.keyboard('{Delete}')
      await act(async () => vi.advanceTimersByTime(5100))
      await toastShown(
        'This still needs you, so it cannot be deleted until it is handled.',
        'error',
      )
      expect(await screen.findByText('First')).toBeInTheDocument()
    })
  })

  describe('Delete all read', () => {
    it('is offered only when Updates has read items, and confirms with the count', async () => {
      handlers.set('DELETE /api/notifications', () => json({ deleted: 2 }))
      mount(
        [],
        [
          [
            item('m1', 'One', { read_at: read }),
            item('m2', 'Two', { read_at: read }),
            item('m3', 'Three'),
          ],
        ],
        { at: `${PAGE}?tab=updates` },
      )
      await screen.findByText('One')
      await chooseAction('Delete all read')
      const dialog = await screen.findByRole('dialog')
      expect(dialog).toHaveTextContent('2 read updates')
      await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
      await waitFor(() =>
        expect(calls.some((c) => c.method === 'DELETE' && c.search.includes('read=true'))).toBe(
          true,
        ),
      )
      const bulk = calls.find((c) => c.method === 'DELETE')!
      expect(bulk.search).toContain('section=updates')
      await toastShown('Deleted 2 read updates', 'success')
    })

    it('is hidden when no update has been read', async () => {
      mount([], [[item('m1', 'One')]], { at: `${PAGE}?tab=updates` })
      await screen.findByText('One')
      await userEvent.click(screen.getByRole('button', { name: 'Inbox actions' }))
      await screen.findByRole('menuitem', { name: 'Mark all as read' })
      expect(screen.queryByRole('menuitem', { name: 'Delete all read' })).not.toBeInTheDocument()
    })
  })
})

describe('Inbox rows on a touch screen', () => {
  it('keeps vertical scrolling on the row', async () => {
    mount([], [[item('m1', 'First', { read_at: read })]], { at: `${PAGE}?tab=updates` })
    await screen.findByText('First')
    expect(wrap('m1')).toHaveStyle({ touchAction: 'pan-y' })
  })
})

async function approveChurn() {
  const find = () => screen.getByRole('button', { name: 'Approve: Churn drivers' })
  await screen.findByText('Churn drivers')
  await waitFor(() => expect(find()).not.toHaveAttribute('aria-disabled', 'true'))
  return find()
}

async function screenFindRow(title: string) {
  await screen.findByText(title)
  return row(title)
}

describe('Inbox resolves in place', () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }))
  afterEach(() => vi.useRealTimers())

  const DECISION = 'POST /api/artifacts/access-requests/req_1/decision'
  const access = () =>
    request('r1', 'Churn drivers', { target_id: 'req_1', body: 'Wants access · Lucie Novak' })

  it.each([
    ['approved', 'success'],
    ['resolved', 'info'],
  ] as const)(
    'waits for the server to report %s before acknowledging the approval',
    async (status, kind) => {
      let respond!: (response: Response) => void
      handlers.set(
        DECISION,
        () =>
          new Promise<Response>((resolve) => {
            respond = resolve
          }),
      )
      mount([access()], [[]])
      await screen.findByText('Churn drivers')
      await userEvent.click(await approveChurn())
      await toastShown(/Churn drivers/, 'info')
      expect(toastAction(/Churn drivers/, 'Undo')).toBeVisible()
      expect(shownToasts().some((toast) => toast.kind === 'success')).toBe(false)
      await waitFor(() => expect(tab(/Needs you/).textContent).not.toContain('1'))
      await act(async () => vi.advanceTimersByTime(4900))
      expect(posts()).not.toContain('/api/artifacts/access-requests/req_1/decision')
      await act(async () => vi.advanceTimersByTime(300))
      await waitFor(() =>
        expect(posts()).toContain('/api/artifacts/access-requests/req_1/decision'),
      )
      expect(shownToasts().some((toast) => toast.kind === 'success')).toBe(false)
      await act(async () => respond(json({ id: 'req_1', status })))
      await toastShown(/Lucie Novak.*Churn drivers/, kind)
      if (status === 'resolved')
        expect(shownToasts().some((toast) => toast.kind === 'success')).toBe(false)
    },
  )

  it('keeps Approve and the a key off until the check answers, and offers a retry when it fails', async () => {
    let failing = true
    handlers.set('GET /api/artifacts/access-requests', () =>
      failing
        ? json({ detail: 'boom' }, 500)
        : json({
            items: [
              {
                id: 'req_1',
                data_outcome: {
                  data: 'blocked',
                  approvable: true,
                  blockers: [{ kind: 'group', id: 'g', name: 'Operations' }],
                },
              },
            ],
          }),
    )
    mount([access()], [[]])
    await screen.findByText(/Couldn't check whether this request can be approved/)
    await userEvent.keyboard('{ArrowDown}')
    await userEvent.keyboard('a')
    await act(async () => vi.advanceTimersByTime(5500))
    expect(posts()).not.toContain('/api/artifacts/access-requests/req_1/decision')
    failing = false
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await approveChurn()
    expect(screen.getByText(/opens the artifact without the data/)).toBeVisible()
  })

  it('stops offering Approve when a later check fails, even with an earlier answer', () => {
    const rows = [
      { id: 'req_1', data_outcome: { data: 'will_see_data', approvable: true, blockers: [] } },
    ] as unknown as Parameters<typeof approvalState>[0]
    expect(approvalState(rows, false, 'req_1').refusal).toBeUndefined()
    expect(approvalState(rows, true, 'req_1')).toMatchObject({ failed: true })
  })

  it('still approves against a server that does not report outcomes', async () => {
    handlers.set('GET /api/artifacts/access-requests', () => json({ items: [{ id: 'other' }] }))
    mount([access()], [[]])
    expect(await approveChurn()).toBeVisible()
  })

  it('disables Approve with the reason when the requester needs data approval', async () => {
    handlers.set('GET /api/artifacts/access-requests', () =>
      json({ items: [{ id: 'req_1', data_outcome: { approvable: false } }] }),
    )
    mount([access()], [[]])
    await screen.findByText('Churn drivers')
    const approve = () => screen.getByRole('button', { name: 'Approve: Churn drivers' })
    await waitFor(() => expect(approve()).toHaveAttribute('aria-disabled', 'true'))
    await userEvent.click(approve())
    await act(async () => vi.advanceTimersByTime(5500))
    expect(posts()).not.toContain('/api/artifacts/access-requests/req_1/decision')
    expect(screen.getByRole('button', { name: 'Decline: Churn drivers' })).toBeEnabled()
  })

  it.each([
    ['request_closed', true],
    ['audience_exceeded', false],
  ] as const)('reconciles the request when approval returns %s', async (code, closed) => {
    const pending = [access()]
    handlers.set(DECISION, () => {
      if (closed) pending.length = 0
      return json(
        {
          detail: {
            error: code,
            message: 'Audience does not cover this person.',
            hint: 'Ask the owner to change the live-data account.',
          },
        },
        409,
      )
    })
    mount(pending, [[]])
    const approve = { name: 'Approve: Churn drivers' }
    await userEvent.click(await approveChurn())
    const reads = () =>
      calls.filter((call) => call.path === LIST && call.search.includes('needs_you')).length
    const before = reads()
    await act(async () => vi.advanceTimersByTime(5500))
    if (closed) {
      await toastShown(/closed/i, 'info')
      expect(shownToasts().some((toast) => toast.kind === 'success')).toBe(false)
      await waitFor(() => expect(reads()).toBeGreaterThan(before))
      expect(screen.queryByRole('button', approve)).toBeNull()
    } else {
      await toastShown(/Ask the owner to change the live-data account/, 'error')
      expect(await screen.findByRole('button', approve)).toBeVisible()
    }
  })

  it('keeps the Undo window when the Inbox is left, and decides once it ends', async () => {
    handlers.set(DECISION, () => json({ id: 'req_1', status: 'approved' }))
    mount([access()], [[]])
    await screen.findByText('Churn drivers')
    await userEvent.click(await approveChurn())
    await toastShown(/Churn drivers/, 'info')
    cleanup()
    await act(async () => vi.advanceTimersByTime(1000))
    expect(posts()).not.toContain('/api/artifacts/access-requests/req_1/decision')
    expect(toastAction(/Churn drivers/, 'Undo')).toBeVisible()
    await act(async () => vi.advanceTimersByTime(4200))
    await waitFor(() => expect(posts()).toContain('/api/artifacts/access-requests/req_1/decision'))
  })

  it('sends a pending decision with keepalive when the page closes after leaving the Inbox', async () => {
    const keepalive: boolean[] = []
    handlers.set(DECISION, (req) => {
      keepalive.push(req.keepalive)
      return json({ id: 'req_1', status: 'approved' })
    })
    mount([access()], [[]])
    await screen.findByText('Churn drivers')
    await userEvent.click(await approveChurn())
    await toastShown(/Churn drivers/, 'info')
    cleanup()
    window.dispatchEvent(new Event('pagehide'))
    await waitFor(() => expect(keepalive).toEqual([true]))
  })

  it('keeps the request when Undo is used', async () => {
    handlers.set(DECISION, () => json({ id: 'req_1', status: 'declined' }))
    mount([access()], [[]])
    await screen.findByText('Churn drivers')
    await userEvent.click(screen.getByRole('button', { name: 'Decline: Churn drivers' }))
    await toastShown(/Churn drivers/, 'info')
    clickToastAction(/Churn drivers/, 'Undo')
    await act(async () => vi.advanceTimersByTime(6000))
    expect(posts()).not.toContain('/api/artifacts/access-requests/req_1/decision')
    expect(screen.getByRole('button', { name: 'Approve: Churn drivers' })).toBeVisible()
  })

  it('approves with the a key on a focused request', async () => {
    handlers.set(DECISION, () => json({ id: 'req_1', status: 'approved' }))
    mount([access()], [[]])
    await approveChurn()
    await userEvent.keyboard('{ArrowDown}')
    await userEvent.keyboard('a')
    await toastShown(/Churn drivers/, 'info')
  })

  it('answers an agent question in a box under its row', async () => {
    let sent: unknown = null
    handlers.set('POST /api/v1/agent-questions/q_1/answer', async (req) => {
      sent = await req.json()
      return json({ status: 'accepted' })
    })
    mount(
      [
        item('n1', 'Renewals radar asks you', {
          kind: 'agent_question',
          target_type: 'agent_question',
          target_id: 'q_1',
          body: 'Which region should the summary cover?',
          needs_you: true,
        }),
      ],
      [[]],
    )
    await screen.findByText('Renewals radar asks you')
    await userEvent.click(screen.getByRole('button', { name: 'Answer: Renewals radar asks you' }))
    await userEvent.type(
      screen.getByRole('textbox', { name: 'Answer: Renewals radar asks you' }),
      'EMEA only',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Send' }))
    await toastShown('Answer sent · the agent carries on')
    expect(sent).toEqual({ text: 'EMEA only' })
  })

  it('retries a failed agent task from its row', async () => {
    handlers.set('POST /api/v1/agent-tasks/t_1/retry', () => json({ id: 't_1', state: 'queued' }))
    mount(
      [
        item('n2', 'Task for Acme could not be finished', {
          kind: 'agent_task_failed',
          target_type: 'agent_task',
          target_id: 't_1',
          needs_you: true,
        }),
      ],
      [[]],
    )
    await screen.findByText('Task for Acme could not be finished')
    await userEvent.click(
      screen.getByRole('button', { name: 'Retry: Task for Acme could not be finished' }),
    )
    await toastShown('Trying the task again')
    expect(posts()).toContain('/api/v1/agent-tasks/t_1/retry')
  })

  const waiting = () =>
    item('n3', 'Confirm a decision recorded in your name: Travel policy', {
      kind: 'decision_confirmation_requested',
      target_type: 'company_decision',
      target_id: 'dec_1',
      needs_you: true,
      url: '/decisions/dec_1',
    })

  it('confirms a decision recorded in your name from its row, after the Undo window', async () => {
    handlers.set('POST /api/decisions/dec_1/confirmation', () =>
      json({ id: 'dec_1', status: 'active' }),
    )
    mount([waiting()], [[]])
    await screen.findByText('Confirm a decision recorded in your name: Travel policy')
    await userEvent.click(
      screen.getByRole('button', {
        name: 'Confirm: Confirm a decision recorded in your name: Travel policy',
      }),
    )
    await toastShown('Confirmed · agents follow this decision now')
    await act(async () => vi.advanceTimersByTime(4900))
    expect(posts()).not.toContain('/api/decisions/dec_1/confirmation')
    await act(async () => vi.advanceTimersByTime(300))
    await waitFor(() => expect(posts()).toContain('/api/decisions/dec_1/confirmation'))
  })

  it('confirms with keepalive when the page closes during the Undo window', async () => {
    const keepalive: boolean[] = []
    handlers.set('POST /api/decisions/dec_1/confirmation', (req) => {
      keepalive.push(req.keepalive)
      return json({ id: 'dec_1', status: 'active' })
    })
    mount([waiting()], [[]])
    await screen.findByText('Confirm a decision recorded in your name: Travel policy')
    await userEvent.click(
      screen.getByRole('button', {
        name: 'Confirm: Confirm a decision recorded in your name: Travel policy',
      }),
    )
    await toastShown('Confirmed · agents follow this decision now')
    cleanup()
    window.dispatchEvent(new Event('pagehide'))
    await waitFor(() => expect(keepalive).toEqual([true]))
  })

  it('keeps the decision waiting when Undo is used on Confirm', async () => {
    handlers.set('POST /api/decisions/dec_1/confirmation', () =>
      json({ id: 'dec_1', status: 'active' }),
    )
    mount([waiting()], [[]])
    await screen.findByText('Confirm a decision recorded in your name: Travel policy')
    await userEvent.click(
      screen.getByRole('button', {
        name: 'Confirm: Confirm a decision recorded in your name: Travel policy',
      }),
    )
    await toastShown('Confirmed · agents follow this decision now')
    clickToastAction('Confirmed · agents follow this decision now', 'Undo')
    await act(async () => vi.advanceTimersByTime(6000))
    expect(posts()).not.toContain('/api/decisions/dec_1/confirmation')
  })
})

describe('Inbox fixes an agent in place', () => {
  const agent = {
    id: 'a1',
    name: 'Pipeline digest',
    slug: 'pipeline-digest',
    status: 'ready',
    is_default: false,
    failed: true,
    stuck: false,
    running: false,
    asking: 0,
    updated_at: '2026-10-07T08:00:00Z',
    ownership: { kind: 'own', owner_active: true },
  }
  const asking = {
    id: 'sch_1',
    agent_id: 'a1',
    agent_name: 'Pipeline digest',
    agent_slug: 'pipeline-digest',
    agent_initials: 'PD',
    agent_is_draft: false,
    agent_kind: 'named',
    attention_count: 1,
    attention_run_ids: ['run_1'],
    attention_summary: {
      all_failed: true,
      count: 1,
      last_status: 'failed',
      last_error_code: 'rate_limit',
      last_message: 'The model was busy',
      fix: { kind: 'retry', label: 'Try again — the model was busy', href: null },
    },
    connection_issues: [],
    enabled: true,
    name: 'Morning',
    run_count: 3,
    schedule: 'daily 06:00',
  }

  beforeEach(() => {
    handlers.set('GET /api/v1/agents/index', () => json({ agents: [agent] }))
    handlers.set('GET /api/v1/agent-schedules', () => json({ data: [asking] }))
  })

  it('retries a failed agent from its row', async () => {
    handlers.set('POST /api/v1/agents/pipeline-digest/schedules/sch_1/runs', () =>
      json({ run_id: 'run_2' }),
    )
    handlers.set('POST /api/v1/agents/pipeline-digest/runs/run_1/acknowledge', () =>
      json({ id: 'run_1' }),
    )
    mount([], [[]])
    const agents = await screen.findByRole('region', { name: 'Agents' })
    await userEvent.click(within(agents).getByRole('button', { name: 'Retry: Pipeline digest' }))
    await toastShown('Running Pipeline digest again')
    expect(posts()).toEqual(
      expect.arrayContaining([
        '/api/v1/agents/pipeline-digest/schedules/sch_1/runs',
        '/api/v1/agents/pipeline-digest/runs/run_1/acknowledge',
      ]),
    )
    expect(posts()).not.toContain('/api/v1/agent-runs/attention/acknowledge')
  })

  it('marks an agent done with Undo before anything is sent', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    handlers.set('POST /api/v1/agent-runs/attention/acknowledge', () =>
      json({ acknowledged: 1, count: 0 }),
    )
    mount([], [[]])
    await screen.findByRole('region', { name: 'Agents' })
    await userEvent.click(screen.getByRole('button', { name: 'Mark done: Pipeline digest' }))
    await toastShown('Marked done · Pipeline digest')
    clickToastAction('Marked done · Pipeline digest', 'Undo')
    await act(async () => vi.advanceTimersByTime(6000))
    expect(posts()).not.toContain('/api/v1/agent-runs/attention/acknowledge')
    vi.useRealTimers()
  })
})

function serveSignal(signal: Partial<{ key: string; href: string | null; failed: boolean }> = {}) {
  handlers.set('GET /api/v1/agents/index', () => json({ agents: [] }))
  handlers.set('GET /api/v1/agent-schedules', () => json({ data: [] }))
  handlers.set('GET /api/admin/dashboard/signals', () =>
    json({
      zone: 'needs_fixing',
      signals: [
        {
          key: 'artifact_viewer_held',
          title: 'Viewer data held by code review',
          zone: 'needs_fixing',
          severity: 'action',
          failed: false,
          count: 1,
          href: '/admin/legacy-queue',
          blurb: '1 version’s viewer data waits for an admin.',
          ...signal,
        },
      ],
    }),
  )
}

describe('Inbox admin checks', () => {
  const SIGNAL_ROW = 'lead:signal:artifact_viewer_held'

  it('opens an admin check in the pane instead of leaving for Admin', async () => {
    const go = vi.spyOn(handoff, 'go').mockImplementation(() => {})
    serveSignal()
    const router = mount([], [[]], { admin: true })
    const checks = await screen.findByRole('region', { name: 'Admin checks' })
    expect(checks.querySelector('a[href="/admin/legacy-queue"]')).toBeNull()
    await userEvent.click(within(checks).getByText('Viewer data held by code review'))
    expect(router.state.location.search).toMatchObject({ item: SIGNAL_ROW })
    const pane = await screen.findByRole('region', { name: 'Viewer data held by code review' })
    expect(
      within(pane).getByText('1 version’s viewer data waits for an admin.'),
    ).toBeInTheDocument()
    expect(within(pane).getByRole('link', { name: 'Open in Admin' })).toHaveAttribute(
      'href',
      '/admin/legacy-queue',
    )
    expect(checks.querySelector(`[data-inbox-row="${SIGNAL_ROW}"] [data-selected]`)).not.toBeNull()
    expect(go).not.toHaveBeenCalled()
    go.mockRestore()
  })

  it('opens the pane from Review too', async () => {
    serveSignal()
    const router = mount([], [[]], { admin: true })
    await userEvent.click(
      await screen.findByRole('button', { name: 'Review: Viewer data held by code review' }),
    )
    expect(router.state.location.search).toMatchObject({ item: SIGNAL_ROW })
    expect(
      await screen.findByRole('region', { name: 'Viewer data held by code review' }),
    ).toBeInTheDocument()
  })

  it('renders the Admin page natively in the pane when the web app serves it', async () => {
    serveSignal({ href: '/me/issues' })
    mount([], [[]], { admin: true, at: `${PAGE}?item=${SIGNAL_ROW}` })
    const pane = await screen.findByRole('region', { name: 'Viewer data held by code review' })
    expect(
      within(pane).getByText('1 version’s viewer data waits for an admin.'),
    ).toBeInTheDocument()
    await waitFor(() => expect(pane.querySelector('.index-page')).not.toBeNull())
    expect(within(pane).getByRole('link', { name: 'Open in Admin' })).toHaveAttribute(
      'href',
      '/me/issues',
    )
  })

  it('says why when a check could not run', async () => {
    serveSignal({ failed: true })
    mount([], [[]], { admin: true, at: `${PAGE}?item=${SIGNAL_ROW}` })
    const pane = await screen.findByRole('region', {
      name: 'Viewer data held by code review: couldn’t check',
    })
    expect(within(pane).getByText(/Agnes couldn’t run this check/)).toBeInTheDocument()
  })

  it('opens a focused check with Enter, walks on with the arrow keys and closes with Esc', async () => {
    const go = vi.spyOn(handoff, 'go').mockImplementation(() => {})
    serveSignal()
    const router = mount([request('r1', 'Lucie wants access', { read_at: read })], [[]], {
      admin: true,
    })
    const checks = await screen.findByRole('region', { name: 'Admin checks' })
    const checkRow = checks.querySelector<HTMLElement>(`[data-inbox-row="${SIGNAL_ROW}"]`)
    await userEvent.keyboard('{ArrowDown}')
    expect(checkRow).toHaveFocus()
    await userEvent.keyboard('{Enter}')
    expect(router.state.location.search).toMatchObject({ item: SIGNAL_ROW })
    expect(go).not.toHaveBeenCalled()
    await userEvent.keyboard('{ArrowDown}')
    await waitFor(() => expect(router.state.location.search).toMatchObject({ item: 'r1' }))
    await userEvent.keyboard('{ArrowUp}')
    await waitFor(() => expect(router.state.location.search).toMatchObject({ item: SIGNAL_ROW }))
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(router.state.location.search).not.toHaveProperty('item'))
    go.mockRestore()
  })

  it('keeps an open check in the pane and marks it clear when a refresh drops it', async () => {
    serveSignal({ href: '/me/issues' })
    mount([], [[]], { admin: true, at: `${PAGE}?item=${SIGNAL_ROW}` })
    const pane = await screen.findByRole('region', { name: 'Viewer data held by code review' })
    await waitFor(() => expect(pane.querySelector('.index-page')).not.toBeNull())
    const page = pane.querySelector('.index-page')
    handlers.set('GET /api/admin/dashboard/signals', () =>
      json({ zone: 'needs_fixing', signals: [] }),
    )
    await lastClient!.refetchQueries({ queryKey: ['home-dashboard', 'signals'] })
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Admin checks' })).toBeNull())
    expect(pane).toBeInTheDocument()
    expect(pane).toHaveAttribute('data-signal-cleared')
    expect(pane.querySelector('.index-page')).toBe(page)
  })

  it('says the check is clear when it is gone from the list', async () => {
    serveSignal()
    mount([], [[]], { admin: true, at: `${PAGE}?item=lead:signal:store_lint` })
    expect(await screen.findByText('Nothing waits here any more')).toBeInTheDocument()
  })

  it('is a link to its own Inbox address, so it can open in a new tab', async () => {
    serveSignal()
    mount([], [[]], { admin: true })
    const checks = await screen.findByRole('region', { name: 'Admin checks' })
    const link = within(checks).getByText('Viewer data held by code review').closest('a')
    expect(link?.getAttribute('href')).toContain('item=lead%3Asignal%3Aartifact_viewer_held')
  })

  it('waits for the admin checks before saying a linked one is clear', async () => {
    serveSignal()
    let release = () => {}
    const signals = handlers.get('GET /api/admin/dashboard/signals')!
    handlers.set(
      'GET /api/admin/dashboard/signals',
      (req) => new Promise<Response>((done) => (release = () => done(signals(req) as Response))),
    )
    mount([], [[]], { admin: true, at: `${PAGE}?item=${SIGNAL_ROW}` })
    await screen.findByRole('region', { name: 'Admin check' })
    expect(screen.queryByText('Nothing waits here any more')).not.toBeInTheDocument()
    release()
    expect(
      await screen.findByRole('region', { name: 'Viewer data held by code review' }),
    ).toBeInTheDocument()
  })

  it('keeps the open check when a type filter is picked', async () => {
    serveSignal()
    mount([request('r1', 'Lucie wants access')], [[]], {
      admin: true,
      at: `${PAGE}?item=${SIGNAL_ROW}&type=Access%20request`,
    })
    expect(
      await screen.findByRole('region', { name: 'Viewer data held by code review' }),
    ).toBeInTheDocument()
  })

  it('still sends agent rows to the agent', async () => {
    serveFailedAgent()
    handlers.set('GET /api/admin/dashboard/signals', () => json({ zone: 'x', signals: [] }))
    mount([], [[]], { admin: true })
    const agents = await screen.findByRole('region', { name: 'Agents' })
    expect(agents.querySelector('[data-inbox-lead] a[href]')).not.toBeNull()
  })
})
