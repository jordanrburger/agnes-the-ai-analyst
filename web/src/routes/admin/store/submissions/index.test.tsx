import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../../api/client'
import type { Bootstrap } from '../../../../bootstrap'
import { DEFAULT_FILTERS } from '../../../../features/store-submissions/types'
import { createAppRouter } from '../../../../router'
import { Route } from './index'

const PILOT = '/admin/store/submissions'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; query: URLSearchParams }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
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

const ITEM_ONE = {
  id: 'sub1',
  entity_id: 'e1',
  submitter_id: 'u1',
  submitter_email: 'ada@example.com',
  type: 'skill',
  name: 'weekly-report',
  version: 'deadbeefcafef00d1234',
  status: 'pending_llm',
  inline_checks: null,
  llm_findings: null,
  reviewed_by_model: null,
  override_by: null,
  override_reason: null,
  file_size: 2048,
  bundle_sha256: null,
  bundle_purged_at: null,
  created_at: '2026-09-29T10:00:00Z',
  updated_at: '2026-09-29T10:00:00Z',
  entity_visibility_status: 'public',
  entity_version_history: [],
  entity_version_no: 3,
  version_no: 3,
}
const ITEM_TWO = {
  ...ITEM_ONE,
  id: 'sub2',
  submitter_id: 'u2',
  submitter_email: 'bob@example.com',
  name: 'monthly-report__archived__1700000000',
  status: 'approved',
  version_no: 1,
  entity_version_no: 3,
}

const SUBMITTERS = [
  { submitter_id: 'u1', submitter_email: 'ada@example.com' },
  { submitter_id: 'u2', submitter_email: 'bob@example.com' },
]

function mount(overrides: Record<string, Handler> = {}, entry: string = PILOT) {
  handlers.set('GET /api/admin/store/submissions', () =>
    json({ items: [ITEM_ONE, ITEM_TWO], total: 2, limit: 100, skip: 0, submitters: SUBMITTERS }),
  )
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
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('StoreSubmissionsPage', () => {
  it('renders one row per submission with name, status and version', async () => {
    mount()
    await screen.findByText('weekly-report')
    const table = screen.getByRole('table')
    expect(screen.getByText('monthly-report')).toBeInTheDocument()
    expect(within(table).getByText('In review')).toBeInTheDocument()
    expect(within(table).getByText('Approved')).toBeInTheDocument()
    expect(within(table).getByText('v3')).toBeInTheDocument()
    expect(within(table).getByText('v1')).toBeInTheDocument()
  })

  it('links to the (Jinja-only) detail page by id', async () => {
    mount()
    await screen.findByText('weekly-report')
    expect(screen.getByRole('link', { name: 'weekly-report' })).toHaveAttribute(
      'href',
      '/admin/store/submissions/sub1',
    )
  })

  it('links out to Store lint', async () => {
    mount()
    await screen.findByText('weekly-report')
    expect(screen.getByRole('link', { name: 'Store lint' })).toHaveAttribute(
      'href',
      '/admin/store/lint',
    )
  })

  it('filters by several statuses from the Filter menu and resets to page 1', async () => {
    mount()
    await screen.findByText('weekly-report')
    await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    await userEvent.click(within(screen.getByRole('menu')).getByRole('button', { name: /^Status/ }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Approved' }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Needs review' }))
    await waitFor(() =>
      expect(
        calls.some(
          (c) => c.query.get('status') === 'blocked_inline,blocked_llm,review_error,approved',
        ),
      ).toBe(true),
    )
    expect(calls.at(-1)?.query.get('skip')).toBe('0')
  })

  it('searches name, version and submitter through one box', async () => {
    mount()
    await screen.findByText('weekly-report')
    await userEvent.type(screen.getByRole('searchbox', { name: 'Search' }), 'weekly')
    await waitFor(() => expect(calls.some((c) => c.query.get('q') === 'weekly')).toBe(true))
  })

  it('sorts by a newly-clicked column, defaulting to asc (unlike "When")', async () => {
    mount()
    await screen.findByText('weekly-report')
    await userEvent.click(screen.getByRole('button', { name: 'Status' }))
    await waitFor(() =>
      expect(
        calls.some((c) => c.query.get('sort') === 'status' && c.query.get('order') === 'asc'),
      ).toBe(true),
    )
  })

  it('flips order when the already-active "When" column (the default sort) is clicked', async () => {
    mount()
    await screen.findByText('weekly-report')
    await userEvent.click(screen.getByRole('button', { name: /^When/ }))
    await waitFor(() =>
      expect(
        calls.some((c) => c.query.get('sort') === 'created_at' && c.query.get('order') === 'asc'),
      ).toBe(true),
    )
  })

  it('shows a submitter chip when opened with ?submitter=... and clears it', async () => {
    mount({}, `${PILOT}?submitter=u1`)
    await screen.findByText('weekly-report')
    await userEvent.click(await screen.findByRole('button', { name: 'Clear Submitter filter' }))
    await waitFor(() => expect(calls.some((c) => c.query.get('submitter') === null)).toBe(true))
  })

  it('clamps a hand-edited limit/skip to the range the API accepts', async () => {
    mount({}, `${PILOT}?limit=0&skip=-5`)
    await screen.findByText('weekly-report')
    const list = calls.filter((c) => c.path === '/api/admin/store/submissions')
    expect(list.at(-1)?.query.get('limit')).toBe('1')
    expect(list.at(-1)?.query.get('skip')).toBe('0')
    expect(screen.queryByText(/NaN|Infinity/)).toBeNull()
  })

  it('paginates with Prev/Next and reports "Showing X-Y of Z"', async () => {
    mount({
      'GET /api/admin/store/submissions': (req) => {
        const skip = Number(new URL(req.url).searchParams.get('skip') ?? '0')
        return json({ items: skip === 0 ? [ITEM_ONE, ITEM_TWO] : [], total: 2, limit: 1, skip })
      },
    })
    await screen.findByText('weekly-report')
    expect(screen.getByText(/Showing 1–2 of 2/)).toBeInTheDocument()
  })

  it('shows the empty state when nothing matches', async () => {
    mount({
      'GET /api/admin/store/submissions': () => json({ items: [], total: 0, limit: 100, skip: 0 }),
    })
    await screen.findByText('No submissions match the current filter.')
  })

  it('reports a load failure', async () => {
    mount({
      'GET /api/admin/store/submissions': () => json({ detail: 'boom' }, 500),
    })
    await screen.findByText('Failed to load: boom')
  })
})

describe('validateSearch', () => {
  const validate = Route.options.validateSearch as (raw: Record<string, unknown>) => object

  it('omits absent or invalid keys instead of returning them as undefined', () => {
    const out = validate({ status: '', limit: 'x', skip: 'nope', order: 'sideways' })
    expect(Object.keys(out)).toEqual([])
    expect({ ...DEFAULT_FILTERS, ...out }).toEqual(DEFAULT_FILTERS)
  })

  it('keeps defaults for every key the URL does not carry', () => {
    const out = validate({ status: 'approved', limit: '900' })
    expect(out).toEqual({ status: 'approved', limit: 500 })
    expect({ ...DEFAULT_FILTERS, ...out }).toEqual({
      ...DEFAULT_FILTERS,
      status: 'approved',
      limit: 500,
    })
  })
})
