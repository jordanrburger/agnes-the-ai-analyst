import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PILOT = '/admin/issues'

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
afterEach(() => vi.unstubAllGlobals())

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

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/admin/issues', (req) => {
    const status = new URL(req.url).searchParams.get('status')
    if (status === 'resolved') return json({ data: [RESOLVED_ONE], count: 1 })
    if (status === 'all') return json({ data: [OPEN_ONE, RESOLVED_ONE], count: 2 })
    return json({ data: [OPEN_ONE], count: 1 })
  })
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PILOT,
    routes: [{ path: PILOT, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PILOT] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

function rowOf(text: string) {
  return screen.getByText(text).closest('tr') as HTMLElement
}

describe('AdminIssuesPage', () => {
  it('loads the Open tab by default and renders one row per report', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    expect(screen.getByRole('radio', { name: 'Open' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByText('#42')).toBeInTheDocument()
    expect(screen.getByText(/ada@example\.com/)).toBeInTheDocument()
    expect(
      calls.some(
        (c) =>
          c.method === 'GET' &&
          c.path === '/api/admin/issues' &&
          c.query.get('status') === 'active',
      ),
    ).toBe(true)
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
          c.path === '/api/admin/issues' &&
          c.query.get('status') === 'resolved',
      ),
    ).toBe(true)
  })

  it('shows the tracker key once a send has landed, otherwise the local number', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    await userEvent.click(screen.getByRole('radio', { name: 'Resolved' }))
    await screen.findByText('TRACK-9')
  })

  it("links the title to the Jinja twin's ?report= deep link, not a drawer", async () => {
    mount()
    await screen.findByText('Export button does nothing')
    const link = within(rowOf('Export button does nothing')).getByRole('link', {
      name: 'Export button does nothing',
    })
    expect(link).toHaveAttribute('href', '/_legacy/admin/issues?report=i1')
  })

  it('labels a waiting report as waiting on the reporter and shows a parked send', async () => {
    mount({
      'GET /api/admin/issues': () =>
        json({
          data: [{ ...OPEN_ONE, status: 'awaiting_customer', external_error: 'tracker rejected' }],
          count: 1,
        }),
    })
    await screen.findByText('Export button does nothing')
    expect(screen.getByText('Waiting on reporter')).toBeInTheDocument()
    expect(screen.getByText('Parked')).toHaveAttribute('title', 'tracker rejected')
  })

  it('shows the empty-tab message for a status with no rows', async () => {
    mount({ 'GET /api/admin/issues': () => json({ data: [], count: 0 }) })
    await screen.findByText('No reports.')
  })

  it('shows the Category column on every tab when the server says the instance categorizes', async () => {
    mount({
      'GET /api/admin/issues': () => json({ data: [OPEN_ONE], count: 1, categorizes: true }),
    })
    await screen.findByText('Export button does nothing')
    expect(screen.getByRole('columnheader', { name: 'Category' })).toBeInTheDocument()
  })

  it('hides the Category column when the server says the instance does not categorize', async () => {
    mount({
      'GET /api/admin/issues': () => json({ data: [RESOLVED_ONE], count: 1, categorizes: false }),
    })
    await screen.findByText('Dashboard is slow')
    expect(screen.queryByRole('columnheader', { name: 'Category' })).toBeNull()
  })

  it('falls back to the loaded rows when the server does not report categorizes', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    expect(screen.queryByRole('columnheader', { name: 'Category' })).toBeNull()
    await userEvent.click(screen.getByRole('radio', { name: 'Resolved' }))
    await screen.findByText('Dashboard is slow')
    expect(screen.getByRole('columnheader', { name: 'Category' })).toBeInTheDocument()
    expect(screen.getByText('performance')).toBeInTheDocument()
  })

  it('reports a load failure through the shared toast', async () => {
    mount({ 'GET /api/admin/issues': () => json({ detail: 'boom' }, 500) })
    await screen.findByText(/Failed to load/)
    expect(toasts.at(-1)?.kind).toBe('error')
  })
})
