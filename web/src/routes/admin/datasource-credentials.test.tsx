import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { DatasourceCredentialsTestProviders } from '../../features/datasource-credentials/testProviders'
import { createAppRouter } from '../../router'

const PAGE = '/admin/datasource-credentials'
const STATUS = '/api/admin/datasource-secrets'
const GWS_ID = `${STATUS}/AGNES_GWS_CLIENT_ID`
const GWS_SECRET = `${STATUS}/AGNES_GWS_CLIENT_SECRET`
const BQ = `${STATUS}/BIGQUERY_SERVICE_ACCOUNT_JSON`
const VALIDATE = '/api/admin/validate-gws-credentials'
const BQ_TEST = '/api/admin/bigquery/test-connection'

type Source = 'env' | 'vault' | 'unset'
type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown; csrf: string | null }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function statusBody(
  sources: { id?: Source; secret?: Source; bq?: Source } = {},
  vaultKeyConfigured = true,
) {
  const entry = (name: string, source: Source = 'unset') => ({
    name,
    source,
    has_value: source !== 'unset',
  })
  return {
    secrets: [
      entry('AGNES_GWS_CLIENT_ID', sources.id),
      entry('AGNES_GWS_CLIENT_SECRET', sources.secret),
      entry('BIGQUERY_SERVICE_ACCOUNT_JSON', sources.bq),
    ],
    can_store_secrets: vaultKeyConfigured,
  }
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const text = await req.clone().text()
    calls.push({
      method: req.method,
      path: url.pathname,
      body: text ? JSON.parse(text) : null,
      csrf: req.headers.get('X-CSRF-Token'),
    })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set(`GET ${STATUS}`, () => json(statusBody()))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Acme' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PAGE] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <DatasourceCredentialsTestProviders>
        <RouterProvider router={router} />
      </DatasourceCredentialsTestProviders>
    </QueryClientProvider>,
  )
}

async function section(name: string) {
  return within(await screen.findByRole('form', { name }))
}

describe('DatasourceCredentialsPage', () => {
  it('renders both sections with their source badges and no stored value', async () => {
    mount({ [`GET ${STATUS}`]: () => json(statusBody({ id: 'vault', bq: 'env' })) })
    expect(await screen.findByRole('heading', { name: 'Instance secrets' })).toBeInTheDocument()
    const gws = await section('Google Drive, Gmail & Calendar')
    expect(document.querySelector('#gws [data-source]')).toHaveTextContent('vault')
    expect(gws.getByLabelText(/^Client ID/)).toHaveValue('')
    const bq = await section('BigQuery')
    expect(document.querySelector('#bigquery [data-source]')).toHaveTextContent('env')
    expect(bq.queryByRole('textbox', { name: /Service account key JSON/ })).toBeNull()
    expect(screen.queryByText(/Vault key not configured/)).toBeNull()
  })

  it('warns when the vault key is missing', async () => {
    mount({ [`GET ${STATUS}`]: () => json(statusBody({}, false)) })
    expect(await screen.findByText(/Vault key not configured/)).toBeInTheDocument()
    const gws = await section('Google Drive, Gmail & Calendar')
    expect(gws.getByRole('button', { name: 'Save' })).toBeDisabled()
    const bq = await section('BigQuery')
    expect(bq.getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  it('reports a partial save and refreshes the stored state', async () => {
    const user = userEvent.setup()
    let statusLoads = 0
    mount({
      [`GET ${STATUS}`]: () => {
        statusLoads += 1
        return json(statusBody())
      },
      [`PUT ${GWS_ID}`]: () => new Response(null, { status: 204 }),
      [`PUT ${GWS_SECRET}`]: () => json({ detail: 'boom' }, 500),
    })
    const gws = await section('Google Drive, Gmail & Calendar')
    await user.type(gws.getByLabelText(/^Client ID/), '1-abc.apps.googleusercontent.com')
    await user.type(gws.getByLabelText(/^Client Secret/), 's3cret')
    await user.click(gws.getByRole('button', { name: 'Save' }))
    expect(
      await screen.findByText(/Client ID saved, but Client Secret was not/),
    ).toBeInTheDocument()
    expect(statusLoads).toBeGreaterThan(1)
  })

  it('stores only the typed Workspace secrets with the CSRF token', async () => {
    const user = userEvent.setup()
    mount({ [`PUT ${GWS_ID}`]: () => new Response(null, { status: 204 }) })
    const gws = await section('Google Drive, Gmail & Calendar')
    await user.type(gws.getByLabelText(/^Client ID/), '1-abc.apps.googleusercontent.com')
    await user.click(gws.getByRole('button', { name: 'Save' }))
    expect(
      await screen.findByText('Drive, Gmail and Calendar credentials saved.'),
    ).toBeInTheDocument()
    const puts = calls.filter((c) => c.method === 'PUT')
    expect(puts.map((c) => c.path)).toEqual([GWS_ID])
    expect(puts[0]?.body).toEqual({ value: '1-abc.apps.googleusercontent.com' })
    expect(puts[0]?.csrf).toBe('csrf-test')
    expect(calls.some((c) => c.path === GWS_SECRET)).toBe(false)
  })

  it('maps a rejected service account onto a readable error', async () => {
    const user = userEvent.setup()
    mount({ [`PUT ${BQ}`]: () => json({ detail: 'invalid_service_account_json' }, 400) })
    const bq = await section('BigQuery')
    await user.type(bq.getByRole('textbox', { name: /Service account key JSON/ }), 'not json')
    await user.click(bq.getByRole('button', { name: 'Save' }))
    expect(await bq.findByText(/Invalid service account JSON/)).toBeInTheDocument()
  })

  it('tests the BigQuery connection and the Client ID format', async () => {
    const user = userEvent.setup()
    mount({
      [`POST ${BQ_TEST}`]: () =>
        json({ ok: true, billing_project: 'billing-1', data_project: 'data-1', elapsed_ms: 42 }),
      [`POST ${VALIDATE}`]: () => json({ valid: false }),
    })
    const bq = await section('BigQuery')
    await user.click(bq.getByRole('button', { name: 'Test connection' }))
    expect(await bq.findByRole('status')).toHaveTextContent('Connected — billing-1 (42 ms)')
    const gws = await section('Google Drive, Gmail & Calendar')
    await user.type(gws.getByLabelText(/^Client ID/), 'nope')
    await user.click(gws.getByRole('button', { name: 'Test' }))
    expect(await gws.findByRole('status')).toHaveTextContent(/Invalid format/)
  })

  it('clears vault-held Workspace credentials after confirmation', async () => {
    const user = userEvent.setup()
    mount({
      [`GET ${STATUS}`]: () => json(statusBody({ id: 'vault', secret: 'vault' })),
      [`DELETE ${GWS_ID}`]: () => new Response(null, { status: 204 }),
      [`DELETE ${GWS_SECRET}`]: () => new Response(null, { status: 204 }),
    })
    await user.click(await screen.findByRole('button', { name: 'Clear' }))
    const dialog = await screen.findByRole('dialog', {
      name: 'Clear Drive, Gmail and Calendar credentials?',
    })
    await user.click(within(dialog).getByRole('button', { name: 'Clear' }))
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual(
        expect.arrayContaining([GWS_ID, GWS_SECRET]),
      ),
    )
  })

  it('shows the failed state when the status cannot be loaded', async () => {
    mount({ [`GET ${STATUS}`]: () => json({ detail: 'nope' }, 500) })
    expect(await screen.findByText(/Couldn't load the secrets\./)).toBeInTheDocument()
  })
})
