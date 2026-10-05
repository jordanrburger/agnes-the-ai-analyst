import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PILOT = '/me/issues'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; query: URLSearchParams }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const toasts: { msg: string; kind?: string }[] = []

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  toasts.length = 0
  window.AgnesIssueReport = { open: vi.fn() }
  vi.stubGlobal('appToast', (opts: { msg: string; kind?: string }) => {
    toasts.push(opts)
  })
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    calls.push({ method: req.method, path: url.pathname, query: url.searchParams })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
  delete window.AgnesIssueReport
})

const OPEN_ONE = {
  id: 'i1',
  number: 42,
  title: 'Export button does nothing',
  status: 'open',
  created_by: 'u1',
  created_by_email: 'ada@example.com',
  external_key: null,
  external_category: null,
  external_error: null,
  last_activity_at: '2026-09-20T10:00:00Z',
  created_at: '2026-09-20T09:00:00Z',
}
const RESOLVED_ONE = {
  ...OPEN_ONE,
  id: 'i2',
  number: 43,
  title: 'Dashboard is slow',
  status: 'resolved',
  external_key: 'TRACK-9',
  external_category: 'performance',
}

const COMMENT = {
  id: 'c1',
  issue_id: 'i1',
  author_id: 's1',
  author_email: 'support@example.com',
  author_display_name: 'Support desk',
  author_kind: 'support',
  body: 'Can you share the table name?',
  created_at: '2026-09-20T11:00:00Z',
  uploads: [],
  removed_attachments: [],
}

const DETAIL = {
  ...OPEN_ONE,
  kind: 'bug',
  body: 'Clicking Export shows a spinner forever.',
  source_surface: 'web',
  page_url: 'https://agnes.example.com/catalog',
  context_json: { app_version: '1.2.3' },
  comment_count: 1,
  comments: [COMMENT],
}

const DETAIL_HANDLERS: Record<string, Handler> = {
  'GET /api/issues/i1': () => json(DETAIL),
}

function mount(overrides: Record<string, Handler> = {}, entry = PILOT) {
  handlers.set('GET /api/issues/mine', (req) => {
    const status = new URL(req.url).searchParams.get('status')
    if (status === 'resolved') return json({ data: [RESOLVED_ONE], count: 1, categorizes: true })
    if (status === 'all')
      return json({ data: [OPEN_ONE, RESOLVED_ONE], count: 2, categorizes: true })
    return json({ data: [OPEN_ONE], count: 1, categorizes: true })
  })
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PILOT,
    routes: [{ path: PILOT, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

function rowOf(text: string) {
  return screen.getByText(text).closest('tr') as HTMLElement
}

describe('MyIssuesPage', () => {
  it('loads the Open tab by default and renders one row per report', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    expect(screen.getByRole('radio', { name: 'Open' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByText('#42')).toBeInTheDocument()
    expect(
      calls.some(
        (c) =>
          c.method === 'GET' && c.path === '/api/issues/mine' && c.query.get('status') === 'active',
      ),
    ).toBe(true)
  })

  it('never shows a Reporter column', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    expect(screen.queryByRole('columnheader', { name: 'Reporter' })).toBeNull()
    expect(screen.queryByText('ada@example.com')).toBeNull()
  })

  it('switches tabs and refetches by status', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    await userEvent.click(screen.getByRole('radio', { name: 'Resolved' }))
    await screen.findByText('Dashboard is slow')
    expect(screen.getByRole('radio', { name: 'Resolved' })).toHaveAttribute('aria-checked', 'true')
    expect(
      calls.some(
        (c) =>
          c.method === 'GET' &&
          c.path === '/api/issues/mine' &&
          c.query.get('status') === 'resolved',
      ),
    ).toBe(true)
  })

  it('links the title to its own ?report= deep link', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    const link = within(rowOf('Export button does nothing')).getByRole('link', {
      name: 'Export button does nothing',
    })
    expect(link).toHaveAttribute('href', '/me/issues?report=i1')
  })

  it('links each report by its row id even when tracker keys collide', async () => {
    mount({
      'GET /api/issues/mine': () =>
        json({
          data: [
            { ...RESOLVED_ONE, id: 'i2', title: 'First' },
            { ...RESOLVED_ONE, id: 'i3', number: 44, title: 'Second' },
          ],
          count: 2,
        }),
    })
    await screen.findByText('First')
    expect(within(rowOf('First')).getByRole('link', { name: 'First' })).toHaveAttribute(
      'href',
      '/me/issues?report=i2',
    )
    expect(within(rowOf('Second')).getByRole('link', { name: 'Second' })).toHaveAttribute(
      'href',
      '/me/issues?report=i3',
    )
  })

  it('keeps the Category column on every tab when the instance categorizes', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    expect(screen.getByRole('columnheader', { name: 'Category' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('radio', { name: 'Resolved' }))
    await screen.findByText('Dashboard is slow')
    expect(screen.getByRole('columnheader', { name: 'Category' })).toBeInTheDocument()
    expect(calls.some((c) => c.query.get('status') === 'all')).toBe(false)
  })

  it('hides the Category column when the instance does not categorize', async () => {
    mount({
      'GET /api/issues/mine': () => json({ data: [RESOLVED_ONE], count: 1, categorizes: false }),
    })
    await screen.findByText('Dashboard is slow')
    expect(screen.queryByRole('columnheader', { name: 'Category' })).not.toBeInTheDocument()
  })

  it('refetches the list after the report dialog files a report', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    const before = calls.filter((c) => c.query.get('status') === 'active').length
    window.dispatchEvent(new CustomEvent('agnes:issue-reported', { detail: { id: 'i9' } }))
    await vi.waitFor(() =>
      expect(calls.filter((c) => c.query.get('status') === 'active').length).toBeGreaterThan(
        before,
      ),
    )
  })

  it('tells the reporter a waiting report is waiting for them', async () => {
    mount({
      'GET /api/issues/mine': () =>
        json({ data: [{ ...OPEN_ONE, status: 'awaiting_customer' }], count: 1, categorizes: true }),
    })
    await screen.findByText('Export button does nothing')
    const row = rowOf('Export button does nothing')
    expect(within(row).getByText('Waiting for you')).toBeInTheDocument()
    expect(within(row).queryByText('Waiting on reporter')).toBeNull()
  })

  it('hides the delivery-failure badge from the reporter', async () => {
    mount({
      'GET /api/issues/mine': () =>
        json({
          data: [{ ...OPEN_ONE, external_error: 'tracker rejected the payload' }],
          count: 1,
          categorizes: true,
        }),
    })
    await screen.findByText('Export button does nothing')
    expect(screen.queryByText('Parked')).toBeNull()
    expect(screen.queryByTitle('tracker rejected the payload')).toBeNull()
  })

  it('polls the list while the page stays open', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      mount()
      await screen.findByText('Export button does nothing')
      const before = calls.filter((c) => c.query.get('status') === 'active').length
      await vi.advanceTimersByTimeAsync(30_000)
      await vi.waitFor(() =>
        expect(calls.filter((c) => c.query.get('status') === 'active').length).toBeGreaterThan(
          before,
        ),
      )
    } finally {
      vi.useRealTimers()
    }
  })

  it('shows the empty-tab message matching the Jinja copy', async () => {
    mount({ 'GET /api/issues/mine': () => json({ data: [], count: 0 }) })
    await screen.findByText('You haven’t reported anything yet.')
    expect(screen.getByText('Report a problem', { selector: 'strong' })).toBeInTheDocument()
  })

  it('opens the report dialog from the primary action', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    await userEvent.click(screen.getByRole('button', { name: 'Report a problem' }))
    expect(window.AgnesIssueReport?.open).toHaveBeenCalled()
  })

  it('opens the report in a side panel when the row is clicked', async () => {
    mount(DETAIL_HANDLERS)
    await screen.findByText('Export button does nothing')
    await userEvent.click(within(rowOf('Export button does nothing')).getByText('#42'))
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
    expect(within(panel).getByText('#42 Export button does nothing')).toBeInTheDocument()
    expect(within(panel).getByText('Can you share the table name?')).toBeInTheDocument()
    expect(within(panel).getByText('Support')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'GET' && c.path === '/api/issues/i1')).toBe(true)
  })

  it('opens the panel on a plain title click instead of navigating away', async () => {
    mount(DETAIL_HANDLERS)
    await screen.findByText('Export button does nothing')
    await userEvent.click(
      within(rowOf('Export button does nothing')).getByRole('link', {
        name: 'Export button does nothing',
      }),
    )
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
  })

  it('opens the panel straight from a ?report= deep link', async () => {
    mount(DETAIL_HANDLERS, PILOT + '?report=i1')
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
  })

  it('posts a comment and refreshes the thread', async () => {
    let posted: unknown = null
    mount({
      ...DETAIL_HANDLERS,
      'POST /api/issues/i1/comments': async (req) => {
        posted = await req.json()
        return json({ ...COMMENT, id: 'c2', body: 'It is the orders table.' }, 201)
      },
    })
    await screen.findByText('Export button does nothing')
    await userEvent.click(within(rowOf('Export button does nothing')).getByText('#42'))
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
    const before = calls.filter((c) => c.path === '/api/issues/i1').length
    await userEvent.type(within(panel).getByLabelText('Add a comment'), 'It is the orders table.')
    await userEvent.click(within(panel).getByRole('button', { name: 'Post comment' }))
    await vi.waitFor(() =>
      expect(calls.filter((c) => c.path === '/api/issues/i1').length).toBeGreaterThan(before),
    )
    expect(posted).toEqual({ body: 'It is the orders table.', attachment_count: 0 })
    expect(within(panel).getByLabelText('Add a comment')).toHaveValue('')
  })

  it('reports a load failure through the shared toast', async () => {
    mount({ 'GET /api/issues/mine': () => json({ detail: 'boom' }, 500) })
    await screen.findByText(/Failed to load/)
    expect(toasts.at(-1)?.kind).toBe('error')
  })
})
