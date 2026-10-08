import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { ServerConfigApi, SettingsResponse } from '../api'
import { AreaConnections } from '.'

const DATA = { areas: [], settings: [], cards: [] } as unknown as SettingsResponse

const PG_ERROR = {
  detail: "'artifacts' requires the Postgres app-state backend.",
  error: 'requires_postgres_backend',
}

type Reply = { data?: unknown; error?: unknown; status?: number }
const reply = ({ data, error, status }: Reply) => ({
  data,
  error,
  response: { ok: error === undefined, status: status ?? (error === undefined ? 200 : 500) },
})

function fakeApi(routes: Record<string, Reply>) {
  const call = vi.fn((method: string) => (path: string) => {
    const r = routes[`${method} ${path}`]
    if (!r) throw new Error(`unexpected ${method} ${path}`)
    return Promise.resolve(reply(r))
  })
  return {
    GET: vi.fn(call('GET')),
    PUT: vi.fn(call('PUT')),
    POST: vi.fn(call('POST')),
    DELETE: vi.fn(call('DELETE')),
  }
}

const client = () =>
  ({
    connectionTests: vi.fn().mockResolvedValue({ results: {} }),
    recordConnectionTest: vi.fn().mockResolvedValue(undefined),
  }) as unknown as ServerConfigApi

function renderIn(ui: ReactNode) {
  const rootRoute = createRootRoute({ component: () => <>{ui}</> })
  const router = createRouter({
    routeTree: rootRoute,
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

const STORE_OK = {
  ok: true,
  backend: 's3',
  bucket: 'files',
  endpoint: null,
  credential_source: 'vault',
  checked_at: new Date().toISOString(),
  latency_ms: 4,
}

const storeRoutes = (over: Record<string, Reply> = {}): Record<string, Reply> => ({
  'GET /api/admin/artifacts/store-credentials': {
    data: { access_key_set: true, secret_key_set: true, source: 'vault' },
  },
  'GET /api/admin/artifacts/usage': {
    data: { bucket: 'files', instance: {}, owners: [], store: STORE_OK },
  },
  'GET /api/admin/observability/otlp-status': {
    data: {
      source: null,
      endpoint_host: null,
      endpoint_refused: false,
      endpoint_pinned: false,
      headers_set: false,
      headers_valid: true,
      content_export: {
        mode: 'off',
        requested_mode: 'off',
        placement: '',
        approved_by: '',
        approved_at: '',
        basis_recorded: false,
        workloads: [],
        warnings: [],
      },
    },
  },
  ...over,
})

/** Cards start compact unless something needs fixing; this opens one to reach its fields. */
async function open(cardId: string) {
  const toggle = await waitFor(() =>
    within(document.getElementById(cardId) as HTMLElement).getByRole('button', {
      name: /^(Set up|Manage)$/,
    }),
  )
  await userEvent.click(toggle)
}

describe('storage and monitoring connections', () => {
  it('does not call saved keys working until the write test passes', async () => {
    const api = fakeApi(
      storeRoutes({
        'POST /api/admin/artifacts/store-probe': {
          data: { ...STORE_OK, ok: false, error: 'auth' },
        },
      }),
    )
    renderIn(<AreaConnections api={api as never} data={DATA} area="server" client={client()} />)
    expect(await screen.findByText('Reachable, writing not tested')).toBeInTheDocument()
    await open('card-artifacts-store-credentials-section')
    await userEvent.click(screen.getByRole('button', { name: 'Test write access' }))
    expect(await screen.findByText(/The store refused the keys/)).toBeInTheDocument()
    expect(screen.getByText('Test failed')).toBeInTheDocument()
  })

  it('keeps the first store key until the second is added, then sends both', async () => {
    const api = fakeApi(
      storeRoutes({
        'GET /api/admin/artifacts/store-credentials': {
          data: { access_key_set: false, secret_key_set: false, source: 'default_chain' },
        },
        'PUT /api/admin/artifacts/store-credentials': {
          data: { access_key_set: true, secret_key_set: true, source: 'vault' },
        },
        'POST /api/admin/artifacts/store-probe': { data: STORE_OK },
      }),
    )
    renderIn(<AreaConnections api={api as never} data={DATA} area="server" client={client()} />)
    const storeCard = (await screen.findByText('File storage')).closest(
      '.connection',
    ) as HTMLElement
    await open('card-artifacts-store-credentials-section')
    await userEvent.type(within(storeCard).getByLabelText('Access key ID'), 'AKID')
    await userEvent.click(
      within(storeCard).getAllByRole('button', { name: 'Save key' })[0] as HTMLElement,
    )
    expect(await screen.findByText(/Now add the secret key/)).toBeInTheDocument()
    expect(screen.getByText(/Waiting for the other key, not saved yet/)).toBeInTheDocument()
    expect(api.PUT).not.toHaveBeenCalled()
    await userEvent.type(within(storeCard).getByLabelText('Secret key'), 'SECRET')
    await userEvent.click(
      within(storeCard).getAllByRole('button', { name: 'Save key' })[1] as HTMLElement,
    )
    expect(api.PUT).toHaveBeenCalledWith('/api/admin/artifacts/store-credentials', {
      body: { access_key: 'AKID', secret_key: 'SECRET' },
    })
  })

  it('asks for confirmation, then removes the store keys', async () => {
    const api = fakeApi(
      storeRoutes({ 'DELETE /api/admin/artifacts/store-credentials': { data: undefined } }),
    )
    renderIn(<AreaConnections api={api as never} data={DATA} area="server" client={client()} />)
    await screen.findByText('Reachable, writing not tested')
    await open('card-artifacts-store-credentials-section')
    const storeCard = document.getElementById(
      'card-artifacts-store-credentials-section',
    ) as HTMLElement
    await userEvent.click(
      within(storeCard).getByRole('button', { name: 'Remove the access key id…' }),
    )
    expect(api.DELETE).not.toHaveBeenCalled()
    await userEvent.click(
      within(screen.getByRole('dialog', { name: 'Remove the access key id?' })).getByRole(
        'button',
        {
          name: 'Remove key',
        },
      ),
    )
    expect(api.DELETE).toHaveBeenCalledWith('/api/admin/artifacts/store-credentials')
  })

  it('shows the calm Postgres note for file storage on DuckDB servers', async () => {
    const api = fakeApi(
      storeRoutes({ 'GET /api/admin/artifacts/usage': { error: PG_ERROR, status: 501 } }),
    )
    renderIn(<AreaConnections api={api as never} data={DATA} area="server" client={client()} />)
    expect(
      await screen.findByText(
        'Needs the full server setup (a Postgres database). Ask whoever runs Agnes.',
      ),
    ).toBeInTheDocument()
    expect(screen.queryByLabelText('Access key ID')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Test write access' })).toBeNull()
  })

  it('says trace export is off with no collector, and blocks the test', async () => {
    const api = fakeApi(storeRoutes())
    renderIn(<AreaConnections api={api as never} data={DATA} area="server" client={client()} />)
    expect(await screen.findByText('Off')).toBeInTheDocument()
    expect(screen.getByText('Set the collector address first.')).toBeInTheDocument()
    expect(screen.getByText('Add its address')).toHaveAttribute(
      'href',
      '/admin/server-config-next/server#setting-observability-otlp-endpoint',
    )
    expect(screen.getByText(/no prompts or answers/)).toBeInTheDocument()
  })

  it('saves trace headers and explains a refused list', async () => {
    const api = fakeApi(
      storeRoutes({
        'PUT /api/admin/observability/otlp-headers': { error: { detail: 'bad' }, status: 422 },
      }),
    )
    renderIn(<AreaConnections api={api as never} data={DATA} area="server" client={client()} />)
    const field = await screen.findByLabelText('Collector auth headers')
    await open('card-otlp-export-section')
    await userEvent.type(field, 'nonsense')
    await userEvent.click(screen.getByRole('button', { name: 'Save key' }))
    expect(await screen.findByText(/not a header list/)).toBeInTheDocument()
    await userEvent.clear(field)
    await userEvent.type(field, 'X-Key=abc')
    await userEvent.click(screen.getByRole('button', { name: 'Save key' }))
    expect(await screen.findByText(/not a valid list of name=value pairs/)).toBeInTheDocument()
  })

  it('sends a test span', async () => {
    const api = fakeApi(
      storeRoutes({
        'GET /api/admin/observability/otlp-status': {
          data: {
            source: 'instance',
            endpoint_host: 'otel.example.com',
            endpoint_refused: false,
            endpoint_pinned: false,
            headers_set: false,
            headers_valid: true,
            content_export: {
              mode: 'off',
              requested_mode: 'off',
              placement: '',
              approved_by: '',
              approved_at: '',
              basis_recorded: false,
              workloads: [],
              warnings: [],
            },
          },
        },
        'POST /api/admin/observability/otlp-test': {
          data: {
            ok: true,
            status_code: 200,
            error: null,
            duration_ms: 42,
            endpoint_host: 'otel.example.com',
          },
        },
      }),
    )
    renderIn(<AreaConnections api={api as never} data={DATA} area="server" client={client()} />)
    await open('card-otlp-export-section')
    await userEvent.click(await screen.findByRole('button', { name: 'Send test span' }))
    expect(await screen.findByText(/otel.example.com accepted it \(42 ms\)/)).toBeInTheDocument()
  })

  it('shows the calm Postgres note for usage reporting on DuckDB servers', async () => {
    const api = fakeApi({
      'GET /api/admin/artifacts/usage-telemetry/status': { error: PG_ERROR, status: 501 },
      'GET /api/admin/artifacts/usage-telemetry/headers': { data: { has_value: false } },
    })
    renderIn(
      <AreaConnections api={api as never} data={DATA} area="integrations" client={client()} />,
    )
    expect(
      await screen.findByText(
        'Needs the full server setup (a Postgres database). Ask whoever runs Agnes.',
      ),
    ).toBeInTheDocument()
  })

  it('reports usage delivery and sends a test record', async () => {
    const api = fakeApi({
      'GET /api/admin/artifacts/usage-telemetry/status': {
        data: {
          enabled: true,
          paused: false,
          endpoint_host: 'usage.example.com',
          headers_set: true,
          backlog: 3,
          oldest_pending_at: null,
          last_success_at: null,
          last_error: null,
          rejected_records: 0,
        },
      },
      'GET /api/admin/artifacts/usage-telemetry/headers': { data: { has_value: true } },
      'POST /api/admin/artifacts/usage-telemetry/test': {
        data: {
          ok: false,
          status_code: 401,
          error: 'The collector said unauthorized',
          duration_ms: 9,
        },
      },
    })
    renderIn(
      <AreaConnections api={api as never} data={DATA} area="integrations" client={client()} />,
    )
    expect(await screen.findByText('Headers saved, not tested')).toBeInTheDocument()
    await open('card-artifacts-usage-telemetry-section')
    await userEvent.click(screen.getByRole('button', { name: 'Send test record' }))
    expect(await screen.findByText(/said unauthorized/)).toBeInTheDocument()
  })
})
