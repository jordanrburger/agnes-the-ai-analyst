import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PILOT = '/admin/sync'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown }[] = []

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
    const text = await req.clone().text()
    calls.push({ method: req.method, path: url.pathname, body: text ? JSON.parse(text) : null })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const ORDERS = {
  id: 'orders',
  name: 'orders',
  source_type: 'keboola',
  bucket: 'in.c-main',
  last_sync_status: 'ok',
  last_sync: '2026-09-29T10:00:00Z',
  last_sync_display: null,
  last_sync_error: null,
  refresh_mode: 'on_change',
  effective_sync_schedule: null,
  sync_schedule: null,
  upstream_changed_at: '2026-09-29T09:00:00Z',
  downloaded_at: '2026-09-29T10:00:00Z',
  last_checked_at: '2026-09-29T10:05:00Z',
  rows: 1000,
  file_size_bytes: 2048,
  query_mode: 'local',
  packaged: true,
  gotchas: [],
  pairs_well_with: [],
  platforms: [],
  sample_questions: [],
}

const KPIS = {
  ...ORDERS,
  id: 'kpis_remote',
  name: 'kpis_remote',
  source_type: 'bigquery',
  bucket: null,
  last_sync_status: 'error',
  last_sync: null,
  last_sync_error: 'permission denied',
  refresh_mode: 'manual',
  query_mode: 'remote',
  rows: null,
  file_size_bytes: null,
}

const TABLES = [ORDERS, KPIS]

function rowOf(name: string) {
  return screen.getByText(name).closest('tr') as HTMLElement
}

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/sync/status', () => json({ locked: false }))
  handlers.set('GET /api/admin/registry', () =>
    json({ tables: TABLES, count: TABLES.length, packaged_read_ok: true }),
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
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PILOT] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('AdminSyncPage', () => {
  it('renders one row per table with the legacy columns', async () => {
    mount()
    await screen.findByText('orders')
    expect(screen.getByText('ok')).toHaveClass('status-pill', 'status-ok')
    expect(screen.getByText('error')).toHaveClass('status-pill', 'status-error')
    expect(screen.getByText('permission denied')).toBeInTheDocument()
    expect(within(rowOf('orders')).getByRole('button', { name: 'Download now' })).toBeEnabled()
    expect(within(rowOf('kpis_remote')).getAllByText('—').length).toBeGreaterThan(0)
  })

  it('shows the total/synced/never/error summary cards', async () => {
    mount()
    await screen.findByText('orders')
    expect(screen.getByText('Total tables').nextElementSibling).toHaveTextContent('2')
    expect(screen.getByText('Synced').nextElementSibling).toHaveTextContent('1')
    expect(screen.getByText('Never synced').nextElementSibling).toHaveTextContent('1')
    expect(screen.getByText('Errors').nextElementSibling).toHaveTextContent('1')
  })

  it('shows the empty state when there are no tables', async () => {
    mount({
      'GET /api/admin/registry': () => json({ tables: [], count: 0, packaged_read_ok: true }),
    })
    await screen.findByText('No tables registered.')
  })

  it('filters client-side on id, source type and bucket', async () => {
    mount()
    await screen.findByText('orders')
    await userEvent.type(screen.getByLabelText('Filter tables'), 'bigquery')
    expect(screen.queryByText('orders')).toBeNull()
    expect(screen.getByText('kpis_remote')).toBeInTheDocument()
  })

  it('triggers a full sweep and reports the started job', async () => {
    mount({
      'POST /api/sync/trigger': () =>
        json({ status: 'triggered', job_id: 'job-1', source: 'all', tables: 'all', message: 'ok' }),
    })
    await screen.findByText('orders')
    await userEvent.click(screen.getByRole('button', { name: 'Trigger sync' }))
    await screen.findByText('Sync started (job job-1)')
    const trigger = calls.find((c) => c.method === 'POST' && c.path === '/api/sync/trigger')
    expect(trigger?.body).toBeNull()
  })

  it('reports an already-running sync on 409 without failing', async () => {
    mount({
      'POST /api/sync/trigger': () =>
        json({ detail: { error: 'sync_already_in_progress', job_id: 'job-2' } }, 409),
    })
    await screen.findByText('orders')
    await userEvent.click(screen.getByRole('button', { name: 'Trigger sync' }))
    await screen.findByText('Sync already running (job job-2)')
  })

  it('downloads a single table via the row action, scoped to that id', async () => {
    mount({
      'POST /api/sync/trigger': () =>
        json({
          status: 'triggered',
          job_id: 'job-3',
          source: 'all',
          tables: ['orders'],
          message: 'ok',
        }),
    })
    await screen.findByText('orders')
    await userEvent.click(within(rowOf('orders')).getByRole('button', { name: 'Download now' }))
    await screen.findByText('Download started for orders (job job-3)')
    const trigger = calls.find((c) => c.method === 'POST' && c.path === '/api/sync/trigger')
    expect(trigger?.body).toEqual({ tables: ['orders'] })
  })

  it('shows the failed-job banner once the triggered job resolves', async () => {
    let statusCalls = 0
    mount({
      'GET /api/sync/status': () => {
        statusCalls += 1
        return json({ locked: statusCalls === 1 })
      },
      'POST /api/sync/trigger': () =>
        json({ status: 'triggered', job_id: 'job-4', source: 'all', tables: 'all', message: 'ok' }),
      'GET /api/jobs/job-4': () =>
        json({
          job: {
            id: 'job-4',
            kind: 'data-refresh',
            status: 'failed',
            error: 'connection refused',
            attempts: 1,
            max_attempts: 3,
            priority: 0,
            payload: {},
            finished_at: '2026-09-29T10:10:00Z',
          },
        }),
    })
    await screen.findByText('orders')
    await userEvent.click(screen.getByRole('button', { name: 'Trigger sync' }))
    await screen.findByText('Sync started (job job-4)')
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('Last sync failed: connection refused'),
    )
    await screen.findByText('Sync failed')
  })

  it('reports a failed load with the legacy toast copy', async () => {
    mount({ 'GET /api/admin/registry': () => json({ detail: 'boom' }, 500) })
    await screen.findByText('Failed to load tables: HTTP 500')
  })
})
