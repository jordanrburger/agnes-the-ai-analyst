import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const requests: { method: string; url: URL; body: unknown }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  requests.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const body = req.method === 'GET' ? undefined : await req.clone().json()
    requests.push({ method: req.method, url, body })
    const handler = handlers.get(`${req.method} ${decodeURIComponent(url.pathname)}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const settle = () => act(async () => void (await new Promise((r) => setTimeout(r, 0))))

const COUNTS = { datasets: 2, metrics: 1, constraints: 1, relationships: 1, glossary: 1 }

function overview(extra: Record<string, unknown> = {}) {
  return {
    slug: 'acme',
    model_id: 'm-1',
    model_name: 'Acme Model',
    description: 'Revenue definitions.',
    is_imported: false,
    source: null,
    source_label: 'Native',
    sync_mode: 'synced',
    detached_at: null,
    source_missing_since: null,
    source_changed_since_detach: false,
    detach_available: false,
    status: 'valid',
    validation_errors: [],
    warehouse_only_metric_count: 0,
    active_tab: 'datasets',
    q: '',
    counts: COUNTS,
    datasets: [
      { name: 'orders', description: 'Order lines', source: 'raw.orders', field_count: 4 },
      { name: 'customers', description: null, source: null, field_count: 2 },
    ],
    metrics: [
      {
        name: 'revenue',
        description: 'Total revenue',
        dialects: ['duckdb', 'bigquery'],
        dataset: 'orders',
      },
    ],
    constraints: [
      {
        name: 'needs_date',
        rule: 'date IS NOT NULL',
        severity: 'error',
        constraint_type: 'required_filter',
        metrics: ['revenue'],
      },
    ],
    relationships: [
      {
        name: 'orders_to_customers',
        from_name: 'orders',
        to_name: 'ghost',
        from_columns: ['customer_id'],
        to_columns: ['id'],
        from_linkable: true,
        to_linkable: false,
      },
    ],
    glossary: [{ term: 'MRR', definition: 'Monthly recurring revenue.', see_also: ['ARR'] }],
    ...extra,
  }
}

function mount({
  path = '/semantic-layer/acme',
  isAdmin = false,
  handler,
}: { path?: string; isAdmin?: boolean; handler?: Handler } = {}) {
  handlers.set(
    'GET /api/semantic-models/acme/overview',
    handler ??
      ((req) => {
        const tab = new URL(req.url).searchParams.get('tab') ?? 'datasets'
        return json(overview({ active_tab: tab }))
      }),
  )
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: isAdmin },
    csrf_token: 'csrf-test',
    instance: { name: 'Agnes', brand: 'Agnes' },
    route: path,
    routes: [{ path: '/semantic-layer/{slug}', spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('SemanticModelOverviewRoute', () => {
  it('shows a loading state before the request settles', async () => {
    let resolve: (() => void) | undefined
    mount({
      handler: () =>
        new Promise((r) => {
          resolve = () => r(json(overview()))
        }),
    })
    expect(await screen.findByText('Loading…')).toBeTruthy()
    resolve?.()
    await settle()
  })

  it('shows a failed state for a server error', async () => {
    mount({ handler: () => json({ detail: 'boom' }, 500) })
    expect(await screen.findByText(/Failed to load/)).toBeTruthy()
  })

  it('renders the model header, the five tabs with counts and the datasets', async () => {
    mount()
    expect(await screen.findByRole('heading', { level: 1, name: 'Acme Model' })).toBeTruthy()
    expect(screen.getByText('Revenue definitions.')).toBeTruthy()
    expect(screen.getByText('Created in Agnes')).toBeTruthy()
    for (const label of [
      'Datasets (2)',
      'Metrics (1)',
      'Constraints (1)',
      'Relationships (1)',
      'Glossary (1)',
    ]) {
      expect(screen.getByRole('tab', { name: label })).toBeTruthy()
    }
    expect(screen.getByRole('link', { name: 'orders' }).getAttribute('href')).toBe(
      '/semantic-layer/acme/dataset:orders',
    )
    expect(screen.getByText('raw.orders')).toBeTruthy()
    expect(
      screen.getAllByRole('link', { name: 'metrics on this dataset →' })[0]?.getAttribute('href'),
    ).toBe('/semantic-layer/acme?tab=metrics&q=orders')
  })

  it('links back to the definitions list', async () => {
    mount()
    await screen.findByRole('heading', { level: 1, name: 'Acme Model' })
    expect(screen.getByRole('link', { name: /Definitions/ }).getAttribute('href')).toBe(
      '/semantic-layer',
    )
  })

  it('returns to the conversation when opened from chat', async () => {
    mount({ path: '/semantic-layer/acme?from_chat=sess_1' })
    await screen.findByRole('heading', { level: 1, name: 'Acme Model' })
    expect(
      screen.getByRole('link', { name: /Back to the conversation/ }).getAttribute('href'),
    ).toBe('/chat?session=sess_1')
    expect(screen.getByRole('tab', { name: 'Metrics (1)' }).getAttribute('href')).toBe(
      '/semantic-layer/acme?tab=metrics&from_chat=sess_1',
    )
  })

  it('ignores a malformed from_chat value', async () => {
    mount({ path: '/semantic-layer/acme?from_chat=../evil' })
    await screen.findByRole('heading', { level: 1, name: 'Acme Model' })
    expect(screen.queryByRole('link', { name: /Back to the conversation/ })).toBeNull()
  })

  it('carries the model_id pin on tab and object links', async () => {
    mount({ path: '/semantic-layer/acme?model_id=m-1' })
    await screen.findByRole('heading', { level: 1, name: 'Acme Model' })
    expect(screen.getByRole('tab', { name: 'Metrics (1)' }).getAttribute('href')).toBe(
      '/semantic-layer/acme?tab=metrics&model_id=m-1',
    )
    expect(screen.getByRole('link', { name: 'orders' }).getAttribute('href')).toBe(
      '/semantic-layer/acme/dataset:orders?model_id=m-1',
    )
    expect(
      requests.find((r) => r.url.pathname.endsWith('/overview'))?.url.searchParams.get('model_id'),
    ).toBe('m-1')
  })

  it('asks the API for the active tab and the q prefilter', async () => {
    mount({ path: '/semantic-layer/acme?tab=metrics&q=orders' })
    await screen.findByRole('heading', { level: 1, name: 'Acme Model' })
    const call = requests.find((r) => r.url.pathname.endsWith('/overview'))
    expect(call?.url.searchParams.get('tab')).toBe('metrics')
    expect(call?.url.searchParams.get('q')).toBe('orders')
    expect(screen.getByRole('link', { name: 'revenue' }).getAttribute('href')).toBe(
      '/semantic-layer/acme/metric:revenue',
    )
    expect(screen.getByText('bigquery')).toBeTruthy()
    expect(
      screen.getByRole('link', { name: 'constraints on this metric →' }).getAttribute('href'),
    ).toBe('/semantic-layer/acme?tab=constraints&q=revenue')
  })

  it('switches tabs in place, keeping the pin and dropping the filter', async () => {
    mount({ path: '/semantic-layer/acme?q=orders&model_id=m-1' })
    await screen.findByRole('heading', { level: 1, name: 'Acme Model' })
    const tab = screen.getByRole('tab', { name: /^Metrics/ })
    expect(fireEvent.click(tab)).toBe(false)
    await waitFor(() => expect(screen.getByRole('link', { name: 'revenue' })).toBeTruthy())
    const last = requests.filter((r) => r.url.pathname.endsWith('/overview')).at(-1)
    expect(last?.url.searchParams.get('tab')).toBe('metrics')
    expect(last?.url.searchParams.get('q')).toBeNull()
    expect(last?.url.searchParams.get('model_id')).toBe('m-1')
  })

  it('distinguishes nothing found from an empty tab', async () => {
    mount({
      path: '/semantic-layer/acme?tab=metrics&q=zzz',
      handler: () => json(overview({ active_tab: 'metrics', metrics: [], q: 'zzz' })),
    })
    expect(await screen.findByText('No metrics match “zzz”.')).toBeTruthy()
  })

  it('says a collection is empty when it has no members at all', async () => {
    mount({
      path: '/semantic-layer/acme?tab=metrics&q=zzz',
      handler: () =>
        json(
          overview({
            active_tab: 'metrics',
            metrics: [],
            q: 'zzz',
            counts: { ...COUNTS, metrics: 0 },
          }),
        ),
    })
    expect(await screen.findByText('No metrics.')).toBeTruthy()
  })

  it('renders constraints with severity and the advisory footer', async () => {
    mount({ path: '/semantic-layer/acme?tab=constraints' })
    await screen.findByRole('heading', { level: 1, name: 'Acme Model' })
    expect(document.querySelector('[data-severity="error"]')?.textContent).toBe('error')
    expect(screen.getByText('date IS NOT NULL')).toBeTruthy()
    expect(screen.getByText(/advisory only/)).toBeTruthy()
  })

  it('links only the declared side of a relationship', async () => {
    mount({ path: '/semantic-layer/acme?tab=relationships' })
    await screen.findByRole('heading', { level: 1, name: 'Acme Model' })
    expect(screen.getByRole('link', { name: 'orders' }).getAttribute('href')).toBe(
      '/semantic-layer/acme/dataset:orders',
    )
    expect(screen.queryByRole('link', { name: 'ghost' })).toBeNull()
    expect(screen.getByText('ghost')).toBeTruthy()
    expect(screen.getByText('customer_id = id')).toBeTruthy()
  })

  it('renders glossary terms linked to their object page', async () => {
    mount({ path: '/semantic-layer/acme?tab=glossary' })
    await screen.findByRole('heading', { level: 1, name: 'Acme Model' })
    expect(screen.getByRole('link', { name: 'MRR' }).getAttribute('href')).toBe(
      '/semantic-layer/acme/glossary:MRR',
    )
    expect(screen.getByText('Monthly recurring revenue.')).toBeTruthy()
  })

  it('shows the imported badge, the invalid badge with its errors and the warehouse-only count', async () => {
    mount({
      handler: () =>
        json(
          overview({
            is_imported: true,
            source_label: 'dbt',
            status: 'invalid',
            validation_errors: ['datasets[0].name is required'],
            warehouse_only_metric_count: 2,
          }),
        ),
    })
    expect(await screen.findByText('Imported from dbt')).toBeTruthy()
    expect(screen.getByText('Invalid')).toBeTruthy()
    expect(screen.getByText('This document failed validation.')).toBeTruthy()
    expect(screen.getByText('datasets[0].name is required')).toBeTruthy()
    expect(screen.getByText(/2 metrics run server-side only/)).toBeTruthy()
  })

  it('states a detached model and offers its export', async () => {
    mount({
      handler: () =>
        json(
          overview({
            is_imported: true,
            source_label: 'dbt',
            sync_mode: 'detached',
            source_changed_since_detach: true,
          }),
        ),
    })
    expect(await screen.findByText('Detached · source changed since detach')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Export detached version' }).getAttribute('href')).toBe(
      '/api/semantic-models/acme.yaml',
    )
  })

  it('lets an admin detach an imported model after confirming', async () => {
    handlers.set('POST /api/admin/semantic-models/m-1/detach', () => json({ ok: true }))
    mount({
      isAdmin: true,
      handler: () =>
        json(overview({ is_imported: true, source_label: 'dbt', detach_available: true })),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Detach to edit' }))
    const dialog = await screen.findByRole('dialog', { name: 'Detach this model?' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Detach' }))
    await waitFor(() =>
      expect(requests.find((r) => r.method === 'POST')?.body).toEqual({ confirm_detach: true }),
    )
  })

  it('withholds the admin actions while the next view is still loading', async () => {
    mount({
      isAdmin: true,
      handler: (req) =>
        new URL(req.url).searchParams.get('tab') === 'metrics'
          ? new Promise<Response>(() => undefined)
          : json(overview({ is_imported: true, source_label: 'dbt', detach_available: true })),
    })
    await screen.findByRole('button', { name: 'Detach to edit' })
    fireEvent.click(screen.getByRole('tab', { name: /^Metrics/ }))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Detach to edit' })).toBeNull())
  })

  it('lets an admin re-attach a detached model after confirming', async () => {
    handlers.set('POST /api/admin/semantic-models/m-1/reattach', () => json({ ok: true }))
    mount({
      isAdmin: true,
      handler: () => json(overview({ is_imported: true, sync_mode: 'detached' })),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Re-attach' }))
    const dialog = await screen.findByRole('dialog', { name: 'Re-attach this model?' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Re-attach' }))
    await waitFor(() =>
      expect(requests.find((r) => r.method === 'POST')?.body).toEqual({ confirm_reattach: true }),
    )
  })

  it('offers no re-attach when the source no longer has the model', async () => {
    mount({
      isAdmin: true,
      handler: () =>
        json(
          overview({
            is_imported: true,
            sync_mode: 'detached',
            source_missing_since: '2026-10-01T00:00:00Z',
          }),
        ),
    })
    await screen.findByText('Detached · source no longer has this model')
    const outside = screen
      .queryAllByRole('button', { name: 'Re-attach' })
      .filter((b) => !b.closest('[role="dialog"]'))
    expect(outside).toHaveLength(0)
  })

  it('hides the admin actions from a non-admin', async () => {
    mount({
      handler: () =>
        json(overview({ is_imported: true, source_label: 'dbt', detach_available: true })),
    })
    await screen.findByRole('heading', { level: 1, name: 'Acme Model' })
    expect(screen.queryByRole('button', { name: 'Detach to edit' })).toBeNull()
  })

  it('tells an admin that editing an imported model needs Postgres', async () => {
    mount({
      isAdmin: true,
      handler: () => json(overview({ is_imported: true, detach_available: false })),
    })
    expect(
      await screen.findByText('Editing an imported model requires the Postgres app-state backend'),
    ).toBeTruthy()
  })
})
