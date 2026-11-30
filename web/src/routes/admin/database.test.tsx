import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PILOT = '/admin/database'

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

const IDLE_STATE = {
  backend: 'duckdb',
  allowed_transitions: ['side_car', 'cloud'],
  applier_last_tick_age_s: 4,
  current_job_id: null,
  url_redacted: null,
}

const MIGRATING_STATE = {
  ...IDLE_STATE,
  backend: 'side_car_in_progress',
  current_job_id: 'job-1',
  url_redacted: 'postgresql://***@db:5432/agnes',
}

const RUNNING_JOB = {
  job_id: 'job-1',
  status: 'running',
  progress_pct: 40,
  current_step: 'Copying tables',
  table_progress: { current_table: 'users', tables_done: 2, tables_total: 5 },
}

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/admin/db/state', () => json(IDLE_STATE))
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

describe('AdminDatabaseRoute', () => {
  it('shows the current backend and available transitions', async () => {
    mount()
    await screen.findByText('DuckDB (on-VM file)')
    expect(screen.getByRole('button', { name: 'Enable side-car Postgres' })).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Migrate straight to managed Postgres' }),
    ).toBeInTheDocument()
  })

  it('disables not-yet-supported transitions', async () => {
    mount({
      'GET /api/admin/db/state': () =>
        json({ ...IDLE_STATE, backend: 'side_car', allowed_transitions: ['duckdb', 'cloud'] }),
    })
    await screen.findByText('Side-car Postgres (container)')
    expect(
      screen.getByRole('button', { name: 'Migrate back to DuckDB (not yet supported)' }),
    ).toHaveAttribute('aria-disabled', 'true')
  })

  it('opens a confirmation dialog and starts a migration', async () => {
    mount({
      'POST /api/admin/db/migrate': () => json({ job_id: 'job-1', status: 'queued' }),
    })
    await screen.findByText('DuckDB (on-VM file)')
    await userEvent.click(screen.getByRole('button', { name: 'Enable side-car Postgres' }))
    await userEvent.click(screen.getByRole('button', { name: 'Start migration' }))
    await screen.findByText('Migration queued')
    const post = calls.find((c) => c.method === 'POST' && c.path === '/api/admin/db/migrate')
    expect(post?.body).toEqual({ target: 'side_car', cloud_url: undefined })
  })

  it('requires a cloud URL before confirming a cloud migration', async () => {
    mount()
    await screen.findByText('DuckDB (on-VM file)')
    await userEvent.click(
      screen.getByRole('button', { name: 'Migrate straight to managed Postgres' }),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Start migration' }))
    await screen.findByText('Cloud Postgres connection URL is required')
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })

  it('sends the cloud URL once filled in', async () => {
    mount({
      'POST /api/admin/db/migrate': () => json({ job_id: 'job-1', status: 'queued' }),
    })
    await screen.findByText('DuckDB (on-VM file)')
    await userEvent.click(
      screen.getByRole('button', { name: 'Migrate straight to managed Postgres' }),
    )
    await userEvent.type(
      screen.getByLabelText('Cloud Postgres connection URL'),
      'postgresql://u:p@host:5432/db',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Start migration' }))
    await screen.findByText('Migration queued')
    const post = calls.find((c) => c.method === 'POST' && c.path === '/api/admin/db/migrate')
    expect(post?.body).toEqual({ target: 'cloud', cloud_url: 'postgresql://u:p@host:5432/db' })
  })

  it('polls and renders the active migration job', async () => {
    mount({
      'GET /api/admin/db/state': () => json(MIGRATING_STATE),
      'GET /api/admin/db/job/job-1': () => json(RUNNING_JOB),
    })
    await screen.findByText('Copying tables — users (2/5)')
    expect(screen.getByRole('button', { name: 'Cancel migration' })).toBeInTheDocument()
  })

  it('cancels the active migration job', async () => {
    mount({
      'GET /api/admin/db/state': () => json(MIGRATING_STATE),
      'GET /api/admin/db/job/job-1': () => json(RUNNING_JOB),
      'POST /api/admin/db/cancel/job-1': () => json({ cancelled: true }),
    })
    await screen.findByText('Copying tables — users (2/5)')
    await userEvent.click(screen.getByRole('button', { name: 'Cancel migration' }))
    await screen.findByText('Cancellation requested')
    expect(calls.some((c) => c.method === 'POST' && c.path === '/api/admin/db/cancel/job-1')).toBe(
      true,
    )
  })

  it('shows a failed job with its error', async () => {
    mount({
      'GET /api/admin/db/state': () => json(MIGRATING_STATE),
      'GET /api/admin/db/job/job-1': () =>
        json({
          ...RUNNING_JOB,
          status: 'failed',
          error: { step: 'copy', message: 'disk full' },
        }),
    })
    expect(await screen.findByRole('alert')).toHaveTextContent('Migration failed')
    expect(screen.getByRole('alert')).toHaveTextContent('copy: disk full')
  })

  it('keeps a failed job on screen after the state stops reporting it', async () => {
    let stateCalls = 0
    mount({
      'GET /api/admin/db/state': () => {
        stateCalls += 1
        return json(stateCalls === 1 ? MIGRATING_STATE : { ...IDLE_STATE, backend: 'duckdb' })
      },
      'GET /api/admin/db/job/job-1': () =>
        json({ ...RUNNING_JOB, status: 'failed', error: { message: 'disk full' } }),
    })
    expect(await screen.findByRole('alert')).toHaveTextContent('disk full')
    await waitFor(() => expect(stateCalls).toBeGreaterThan(1))
    expect(screen.getByRole('alert')).toHaveTextContent('Migration failed')
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
    await screen.findByRole('button', { name: 'Enable side-car Postgres' })
    expect(screen.queryByText('Migration failed')).not.toBeInTheDocument()
  })

  it('does not offer cancellation for a pending job', async () => {
    mount({
      'GET /api/admin/db/state': () => json(MIGRATING_STATE),
      'GET /api/admin/db/job/job-1': () => json({ ...RUNNING_JOB, status: 'pending' }),
    })
    await screen.findByText('Queued — waiting for the host applier to pick up the job…')
    expect(screen.queryByRole('button', { name: 'Cancel migration' })).not.toBeInTheDocument()
  })

  it('keeps polling the job after a failed first fetch', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    let jobCalls = 0
    mount({
      'GET /api/admin/db/state': () => json(MIGRATING_STATE),
      'GET /api/admin/db/job/job-1': () => {
        jobCalls += 1
        return jobCalls === 1 ? json({ detail: 'restarting' }, 502) : json(RUNNING_JOB)
      },
    })
    await waitFor(() => expect(jobCalls).toBe(1))
    await act(() => vi.advanceTimersByTimeAsync(2000))
    expect(await screen.findByText('Copying tables — users (2/5)')).toBeInTheDocument()
  })

  it('masks the cloud URL input', async () => {
    mount()
    await screen.findByText('DuckDB (on-VM file)')
    await userEvent.click(
      screen.getByRole('button', { name: 'Migrate straight to managed Postgres' }),
    )
    expect(screen.getByLabelText('Cloud Postgres connection URL')).toHaveAttribute(
      'type',
      'password',
    )
  })

  it('shows the no-transitions message when none are allowed', async () => {
    mount({
      'GET /api/admin/db/state': () => json({ ...IDLE_STATE, allowed_transitions: [] }),
    })
    await screen.findByText(
      (_content, element) =>
        element?.tagName.toLowerCase() === 'p' &&
        element.textContent === 'No transitions available from duckdb — this is a terminal state.',
    )
  })

  it('shows a failure state when the backend state request fails', async () => {
    mount({ 'GET /api/admin/db/state': () => json({ detail: 'boom' }, 500) })
    await screen.findByText(/Couldn't load the database backend state\./)
  })
})
