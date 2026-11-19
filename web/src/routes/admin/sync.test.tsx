import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import { toastShown } from '../../test-toasts'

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
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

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

function jobBody(id: string, status: string, error: string | null = null) {
  return json({
    job: {
      id,
      kind: 'data-refresh',
      status,
      error,
      attempts: 1,
      max_attempts: 3,
      priority: 0,
      payload: {},
      finished_at: '2026-09-29T10:10:00Z',
    },
  })
}

function triggered(jobId: string) {
  return json({ status: 'triggered', job_id: jobId, source: 'all', tables: 'all', message: 'ok' })
}

function countCalls(method: string, path: string) {
  return calls.filter((c) => c.method === method && c.path === path).length
}

function rowOf(name: string) {
  return screen.getByText(name).closest('tr') as HTMLElement
}

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/sync/status', () => json({ locked: false }))
  handlers.set('GET /api/jobs', () => json({ jobs: [] }))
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
    expect(within(rowOf('orders')).getByText('Synced')).toBeInTheDocument()
    expect(screen.getByText('Failed', { selector: '.status-mark__label' })).toBeInTheDocument()
    expect(screen.getByText('permission denied')).toBeInTheDocument()
    expect(within(rowOf('orders')).getByRole('button', { name: 'Download now' })).toBeEnabled()
    expect(within(rowOf('kpis_remote')).getAllByText('—').length).toBeGreaterThan(0)
  })

  it('shows the total/synced/never/error summary cards', async () => {
    mount()
    await screen.findByText('orders')
    expect(screen.getByText('Total tables').nextElementSibling).toHaveTextContent('2')
    expect(screen.getByText('Synced', { selector: 'dt' }).nextElementSibling).toHaveTextContent('1')
    expect(screen.getByText('Never synced').nextElementSibling).toHaveTextContent('1')
    expect(screen.getByText('Errors').nextElementSibling).toHaveTextContent('1')
    for (const label of ['Total tables', 'Synced', 'Never synced', 'Errors']) {
      const term = screen.getByText(label, { selector: 'dt' })
      expect(term.tagName).toBe('DT')
      expect(term.nextElementSibling?.tagName).toBe('DD')
      expect(term.closest('dl')).not.toBeNull()
    }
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
    expect(screen.getByText('2 tables')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Filter tables'), 'bigquery')
    expect(screen.queryByText('orders')).toBeNull()
    expect(screen.getByText('kpis_remote')).toBeInTheDocument()
    expect(screen.getByText('1 of 2 tables')).toHaveAttribute('aria-live', 'polite')
  })

  it('triggers a full sweep and reports the started job', async () => {
    mount({
      'POST /api/sync/trigger': () =>
        json({ status: 'triggered', job_id: 'job-1', source: 'all', tables: 'all', message: 'ok' }),
    })
    await screen.findByText('orders')
    await userEvent.click(screen.getByRole('button', { name: 'Trigger sync' }))
    await toastShown('Sync started (job job-1)')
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
    await toastShown('Sync already running (job job-2)')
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
    await toastShown('Download started for orders (job job-3)')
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
    await toastShown('Sync started (job job-4)')
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('Last sync failed: connection refused'),
    )
    await toastShown('Sync failed')
  })

  it('reports a failed load with the legacy toast copy', async () => {
    mount({ 'GET /api/admin/registry': () => json({ detail: 'boom' }, 500) })
    await toastShown(
      'Failed to load tables: Something went wrong on the server. Reload the page and try again.',
    )
  })

  it('shows the failed state instead of loading when the first registry read fails', async () => {
    const view = mount({ 'GET /api/admin/registry': () => json({ detail: 'boom' }, 500) })
    await toastShown(
      'Failed to load tables: Something went wrong on the server. Reload the page and try again.',
    )
    await within(view.container).findByText('Failed to load tables: HTTP 500')
    expect(screen.queryByText('Loading…')).not.toBeInTheDocument()
  })

  it('keeps the loaded rows visible when a later poll fails during a sync', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    let registryCalls = 0
    const view = mount({
      'GET /api/sync/status': () => json({ locked: true }),
      'GET /api/admin/registry': () => {
        registryCalls += 1
        return registryCalls === 1
          ? json({ tables: TABLES, count: TABLES.length, packaged_read_ok: true })
          : json({ detail: 'boom' }, 500)
      },
    })
    await screen.findByText('orders')
    await vi.advanceTimersByTimeAsync(3000)
    await toastShown(
      'Failed to load tables: Something went wrong on the server. Reload the page and try again.',
    )
    expect(within(view.container).queryByText('Failed to load tables: HTTP 500')).toBeNull()
    expect(screen.getByText('orders')).toBeInTheDocument()
    expect(screen.getByText('kpis_remote')).toBeInTheDocument()
  })
  it('stops polling once the page unmounts, even with a status request in flight', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    let release: (() => void) | undefined
    let statusCalls = 0
    const view = mount({
      'GET /api/sync/status': () => {
        statusCalls += 1
        if (statusCalls === 1) return json({ locked: false })
        return new Promise<Response>((resolve) => {
          release = () => resolve(json({ locked: false }))
        })
      },
    })
    await screen.findByText('orders')
    await vi.advanceTimersByTimeAsync(5000)
    await waitFor(() => expect(release).toBeDefined())
    view.unmount()
    release?.()
    await vi.advanceTimersByTimeAsync(20000)
    expect(countCalls('GET', '/api/sync/status')).toBe(2)
  })

  it('keeps following a job whose lookup failed transiently', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    let jobCalls = 0
    mount({
      'POST /api/sync/trigger': () => triggered('job-6'),
      'GET /api/jobs/job-6': () => {
        jobCalls += 1
        return jobCalls === 1
          ? json({ detail: 'unavailable' }, 503)
          : jobBody('job-6', 'failed', 'timeout')
      },
    })
    await screen.findByText('orders')
    await userEvent.click(screen.getByRole('button', { name: 'Trigger sync' }))
    await toastShown('Sync started (job job-6)')
    await waitFor(() => expect(jobCalls).toBe(1))
    await vi.advanceTimersByTimeAsync(3000)
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('Last sync failed: timeout'),
    )
  })

  it('reloads the table registry when the tracked job finishes', async () => {
    let registryCalls = 0
    mount({
      'GET /api/admin/registry': () => {
        registryCalls += 1
        const tables =
          registryCalls === 1 ? TABLES : [{ ...ORDERS, last_sync_status: 'error' }, KPIS]
        return json({ tables, count: tables.length, packaged_read_ok: true })
      },
      'POST /api/sync/trigger': () => triggered('job-5'),
      'GET /api/jobs/job-5': () => jobBody('job-5', 'completed'),
    })
    await screen.findByText('orders')
    await userEvent.click(screen.getByRole('button', { name: 'Trigger sync' }))
    await waitFor(() => expect(registryCalls).toBe(2))
    await waitFor(() =>
      expect(screen.getAllByText('Failed', { selector: '.status-mark__label' })).toHaveLength(2),
    )
  })

  it('clears the previous failure banner when a new job succeeds', async () => {
    const jobs = ['job-a', 'job-b']
    mount({
      'POST /api/sync/trigger': () => triggered(jobs.shift() ?? 'job-z'),
      'GET /api/jobs/job-a': () => jobBody('job-a', 'failed', 'connection refused'),
      'GET /api/jobs/job-b': () => jobBody('job-b', 'completed'),
    })
    await screen.findByText('orders')
    await userEvent.click(screen.getByRole('button', { name: 'Trigger sync' }))
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('Last sync failed: connection refused'),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Trigger sync' }))
    await toastShown('Sync started (job job-b)')
    await waitFor(() => expect(screen.queryByText(/Last sync failed/)).toBeNull())
  })

  it('still follows an accepted sync when a newer download fails first', async () => {
    let release: (() => void) | undefined
    mount({
      'POST /api/sync/trigger': async (req) => {
        const text = await req.text()
        if (text) return json({ detail: 'boom' }, 500)
        return new Promise<Response>((resolve) => {
          release = () => resolve(triggered('job-8'))
        })
      },
      'GET /api/jobs/job-8': () => jobBody('job-8', 'failed', 'disk full'),
    })
    await screen.findByText('orders')
    await userEvent.click(screen.getByRole('button', { name: 'Trigger sync' }))
    await waitFor(() => expect(release).toBeDefined())
    await userEvent.click(within(rowOf('orders')).getByRole('button', { name: 'Download now' }))
    await toastShown(/^Download failed: /)
    release?.()
    await toastShown('Sync started (job job-8)')
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('Last sync failed: disk full'),
    )
  })

  it('ignores a second trigger click while the first is in flight', async () => {
    let release: (() => void) | undefined
    mount({
      'POST /api/sync/trigger': () =>
        new Promise<Response>((resolve) => {
          release = () => resolve(triggered('job-7'))
        }),
      'GET /api/jobs/job-7': () => jobBody('job-7', 'running'),
    })
    await screen.findByText('orders')
    await userEvent.click(screen.getByRole('button', { name: 'Trigger sync' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Triggering…' }))
    await waitFor(() => expect(release).toBeDefined())
    expect(countCalls('POST', '/api/sync/trigger')).toBe(1)
    release?.()
    await toastShown('Sync started (job job-7)')
    expect(countCalls('POST', '/api/sync/trigger')).toBe(1)
  })

  it('cancels the live sync job from the page', async () => {
    mount({
      'GET /api/sync/status': () => json({ locked: true }),
      'GET /api/jobs': (req) => {
        const query = new URL(req.url).searchParams
        if (query.get('kind') !== 'data-refresh' || query.get('status') !== 'running')
          return json({ jobs: [] })
        return json({
          jobs: [
            {
              id: 'job-9',
              kind: 'data-refresh',
              status: 'running',
              error: null,
              attempts: 1,
              max_attempts: 3,
              priority: 0,
              payload: {},
            },
          ],
        })
      },
      'POST /api/sync/cancel': () =>
        json({
          status: 'cancelled',
          cancelled: [{ job_id: 'job-9', was: 'running' }],
          message: 'Data sync cancelled.',
        }),
    })
    await screen.findByText('orders')
    await userEvent.click(await screen.findByRole('button', { name: 'Cancel sync' }))
    await userEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancel sync' }),
    )
    await waitFor(() => expect(countCalls('POST', '/api/sync/cancel')).toBe(1))
    expect(calls.find((c) => c.method === 'POST' && c.path === '/api/sync/cancel')?.body).toEqual({
      job_id: 'job-9',
    })
  })
})
