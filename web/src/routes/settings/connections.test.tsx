import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import type {
  ConnectBanner,
  ConnectionSource,
  SourceCredential,
} from '../../features/my-connections/api'
import { createAppRouter } from '../../router'

const PAGE = '/settings/connections'
const LIST = '/api/me/connections'

type Handler = (req: Request) => Response | Promise<Response>

const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; search: string; body: unknown }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const NO_BANNER: ConnectBanner = {
  connected_source: '',
  connected_name: '',
  connect_error: '',
  retry_source: '',
  connect_error_admin_fix_source: '',
}

function source(id: string, extra: Partial<ConnectionSource> = {}): ConnectionSource {
  return {
    id,
    name: id.toUpperCase(),
    auth_kind: 'secret',
    can_act: true,
    has_secret: false,
    stored: false,
    has_tools: true,
    source_has_tools: true,
    connect_hint: '',
    expires_at: null,
    updated_at: null,
    ...extra,
  } as ConnectionSource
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
      search: url.search,
      body: text ? JSON.parse(text) : null,
    })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

function credential(extra: Partial<SourceCredential> = {}): SourceCredential {
  return {
    connection: 'bigquery',
    label: 'Google (BigQuery)',
    status: 'not_connected',
    connected: false,
    stored: false,
    required: false,
    display_key: null,
    updated_at: null,
    ...extra,
  }
}

function mount({
  sources = [] as ConnectionSource[],
  credentials = [] as SourceCredential[],
  banner = NO_BANNER,
  isAdmin = false,
  entry = PAGE,
  overrides = {} as Record<string, Handler>,
} = {}) {
  const state = { sources: [...sources], credentials: [...credentials] }
  handlers.set(`GET ${LIST}`, () =>
    json({
      is_admin: isAdmin,
      sources: state.sources,
      source_credentials: state.credentials,
      banner,
    }),
  )
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: isAdmin },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return state
}

async function card(id: string) {
  await waitFor(() => expect(document.getElementById(`source-${id}`)).not.toBeNull())
  return within(document.getElementById(`source-${id}`) as HTMLElement)
}

describe('/settings/connections', () => {
  it('shows the empty state when no per-user source is granted', async () => {
    mount()
    expect(await screen.findByText(/You have no per-user MCP sources to connect/)).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Connections' })).toBeTruthy()
  })

  it('labels each card by connection state and auth kind', async () => {
    mount({
      sources: [
        source('jira', { has_secret: true, stored: true }),
        source('gh', { auth_kind: 'oauth', stored: true, has_secret: false }),
        source('wiki', { auth_kind: 'oauth' }),
      ],
    })
    const jira = await card('jira')
    expect(jira.getByText('Connected')).toBeTruthy()
    expect(jira.getByText(/Uses your personal token — Agnes calls this source as you/)).toBeTruthy()
    expect(jira.getByRole('button', { name: 'Replace token' })).toBeTruthy()
    expect(jira.getByRole('button', { name: 'Remove' })).toBeTruthy()

    const gh = await card('gh')
    expect(gh.getByText('Sign-in expired')).toBeTruthy()
    expect(gh.getByRole('link', { name: 'Reconnect' }).getAttribute('href')).toBe(
      '/api/mcp/sources/gh/oauth/authorize',
    )
    expect(gh.getByRole('button', { name: 'Disconnect' })).toBeTruthy()

    const wiki = await card('wiki')
    expect(wiki.getByText('Sign in needed')).toBeTruthy()
    expect(wiki.getByRole('link', { name: 'Connect with WIKI' })).toBeTruthy()
    expect(wiki.queryByRole('button', { name: 'Disconnect' })).toBeNull()
  })

  it('asks for a token before saving, then saves and refreshes', async () => {
    const state = mount({
      sources: [source('jira')],
      overrides: {
        'PUT /api/mcp/sources/jira/my-secret': () => {
          state.sources = [source('jira', { has_secret: true, stored: true })]
          return new Response(null, { status: 204 })
        },
      },
    })
    const jira = await card('jira')
    await userEvent.click(jira.getByRole('button', { name: 'Connect' }))
    expect(jira.getByText('Enter your token first.')).toBeTruthy()

    await userEvent.type(jira.getByPlaceholderText('Paste your token'), 'tok-1')
    await userEvent.click(jira.getByRole('button', { name: 'Connect' }))
    await waitFor(() => expect(jira.getByText('Connected')).toBeTruthy())
    const put = calls.find((c) => c.method === 'PUT')
    expect(put?.body).toEqual({ value: 'tok-1' })
  })

  it('reports a failed save with its status', async () => {
    mount({
      sources: [source('jira')],
      overrides: {
        'PUT /api/mcp/sources/jira/my-secret': () => json({ detail: 'nope' }, 400),
      },
    })
    const jira = await card('jira')
    await userEvent.type(jira.getByPlaceholderText('Paste your token'), 'tok-1')
    await userEvent.click(jira.getByRole('button', { name: 'Connect' }))
    expect(await jira.findByText('Save failed (400).')).toBeTruthy()
  })

  it('tests a stored token and shows the outcome', async () => {
    mount({
      sources: [source('jira', { has_secret: true, stored: true })],
      overrides: {
        'POST /api/mcp/sources/jira/my-secret/test': () =>
          json({ ok: true, message: 'ok', tool_count: 4 }),
      },
    })
    const jira = await card('jira')
    await userEvent.click(jira.getByRole('button', { name: 'Test' }))
    expect(await jira.findByText('Works — 4 tools reachable.')).toBeTruthy()
  })

  it('shows the server detail when a test fails', async () => {
    mount({
      sources: [source('jira', { has_secret: true, stored: true })],
      overrides: {
        'POST /api/mcp/sources/jira/my-secret/test': () =>
          json({ detail: 'Upstream rejected the token' }, 400),
      },
    })
    const jira = await card('jira')
    await userEvent.click(jira.getByRole('button', { name: 'Test' }))
    expect(await jira.findByText('Upstream rejected the token')).toBeTruthy()
  })

  it('removes a token only after confirmation', async () => {
    const state = mount({
      sources: [source('jira', { has_secret: true, stored: true })],
      overrides: {
        'DELETE /api/mcp/sources/jira/my-secret': () => {
          state.sources = [source('jira')]
          return new Response(null, { status: 204 })
        },
      },
    })
    const jira = await card('jira')
    await userEvent.click(jira.getByRole('button', { name: 'Remove' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Remove your token for this source?')).toBeTruthy()
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(jira.getByText('Sign in needed')).toBeTruthy())
  })

  it('disconnects an OAuth connection after confirmation', async () => {
    mount({
      sources: [source('gh', { auth_kind: 'oauth', has_secret: true, stored: true })],
      overrides: {
        'DELETE /api/mcp/sources/gh/oauth/connection': () => json({ detail: 'gone' }, 404),
      },
    })
    const gh = await card('gh')
    await userEvent.click(gh.getByRole('button', { name: 'Disconnect' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Disconnect' }))
    expect(await gh.findByText('Disconnect failed (404).')).toBeTruthy()
  })

  it('explains missing tools and links admins to the source', async () => {
    mount({
      isAdmin: true,
      sources: [
        source('jira', { source_has_tools: false }),
        source('gh', { has_tools: false, has_secret: true, stored: true }),
      ],
    })
    const jira = await card('jira')
    expect(jira.getByText(/No tools are enabled for this source yet/)).toBeTruthy()
    expect(jira.getByRole('link', { name: 'open the admin page' }).getAttribute('href')).toBe(
      '/admin/mcp-sources/jira',
    )
    const gh = await card('gh')
    expect(gh.getByText(/You no longer have access to this source's tools/)).toBeTruthy()
  })

  it('renders the connect banners and forwards the callback params', async () => {
    mount({
      entry: `${PAGE}?connect_error=denied&retry=gh`,
      banner: { ...NO_BANNER, connect_error: 'denied', retry_source: 'gh' },
    })
    expect(await screen.findByText(/Connect failed: denied\./)).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Try again' }).getAttribute('href')).toBe(
      '/api/mcp/sources/gh/oauth/authorize',
    )
    const list = calls.find((c) => c.path === LIST)
    expect(list?.search).toContain('connect_error=denied')
    expect(list?.search).toContain('retry=gh')
  })

  it('confirms a completed connect', async () => {
    mount({
      entry: `${PAGE}?connected=gh`,
      banner: { ...NO_BANNER, connected_source: 'gh', connected_name: 'GitHub' },
    })
    expect(await screen.findByText('GitHub')).toBeTruthy()
    expect(screen.getByText(/Agnes can now call it as you/)).toBeTruthy()
  })

  it('shows a connect error beside a completed connect', async () => {
    mount({
      entry: `${PAGE}?connected=gh&connect_error=token_exchange_failed`,
      banner: {
        ...NO_BANNER,
        connected_source: 'gh',
        connected_name: 'GitHub',
        connect_error: 'token_exchange_failed',
      },
    })
    expect(await screen.findByText('GitHub')).toBeTruthy()
    expect(screen.getByText(/Connect failed: token_exchange_failed\./)).toBeTruthy()
  })

  it('asks for the BigQuery connection when passthrough requires it', async () => {
    mount({ credentials: [credential({ required: true })] })
    const bq = await card('cred-bigquery')
    expect(bq.getByText('Google (BigQuery)')).toBeTruthy()
    expect(bq.getByText('Sign in needed')).toBeTruthy()
    expect(bq.getByText(/BigQuery queries are refused until you connect/)).toBeTruthy()
    expect(bq.getByRole('link', { name: 'Connect Google account' }).getAttribute('href')).toBe(
      '/api/source-credentials/bigquery/connect',
    )
    expect(bq.queryByRole('button', { name: 'Disconnect' })).toBeNull()
    expect(screen.queryByText(/You have no per-user MCP sources to connect/)).toBeNull()
  })

  it('shows a connected BigQuery account and disconnects it after confirmation', async () => {
    const state = mount({
      credentials: [
        credential({
          status: 'active',
          connected: true,
          stored: true,
          required: true,
          display_key: 'ada@example.com',
          updated_at: '2026-10-05T10:00:00+00:00',
        }),
      ],
      overrides: {
        'DELETE /api/source-credentials/bigquery': () => {
          state.credentials = [credential({ required: true })]
          return new Response(null, { status: 204 })
        },
      },
    })
    const bq = await card('cred-bigquery')
    expect(bq.getByText('Connected')).toBeTruthy()
    expect(bq.getByText('Account: ada@example.com')).toBeTruthy()
    expect(bq.queryByText(/BigQuery queries are refused/)).toBeNull()
    expect(bq.getByRole('link', { name: 'Reconnect' })).toBeTruthy()
    await userEvent.click(bq.getByRole('button', { name: 'Disconnect' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Disconnect your account?')).toBeTruthy()
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Disconnect' }))
    await waitFor(() => expect(bq.getByText('Sign in needed')).toBeTruthy())
    const del = calls.find((c) => c.method === 'DELETE')
    expect(del?.path).toBe('/api/source-credentials/bigquery')
  })

  it('reports an expired BigQuery account and a failed disconnect', async () => {
    mount({
      credentials: [credential({ status: 'expired', stored: true, required: true })],
      overrides: {
        'DELETE /api/source-credentials/bigquery': () => json({ detail: 'nope' }, 500),
      },
    })
    const bq = await card('cred-bigquery')
    expect(bq.getByText('Sign-in expired')).toBeTruthy()
    expect(bq.getByText(/BigQuery queries are refused until you connect/)).toBeTruthy()
    expect(bq.getByRole('link', { name: 'Reconnect' })).toBeTruthy()
    await userEvent.click(bq.getByRole('button', { name: 'Disconnect' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Disconnect' }))
    expect(await bq.findByText('Disconnect failed (500).')).toBeTruthy()
  })

  it('renders the BigQuery connect error text the server maps', async () => {
    mount({
      entry: `${PAGE}?connect_error=identity_mismatch`,
      banner: {
        ...NO_BANNER,
        connect_error:
          'connect the Google account that matches your sign-in (same, verified email)',
      },
      credentials: [credential({ required: true })],
    })
    expect(
      await screen.findByText(/Connect failed: connect the Google account that matches/),
    ).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Try again' })).toBeNull()
    const list = calls.find((c) => c.path === LIST)
    expect(list?.search).toContain('connect_error=identity_mismatch')
  })

  it('focuses the token field of the source named in the URL', async () => {
    mount({ entry: `${PAGE}?source=jira`, sources: [source('gh'), source('jira')] })
    const jira = await card('jira')
    const input = jira.getByPlaceholderText('Paste your token')
    await waitFor(() => expect(document.activeElement).toBe(input))
  })
})
