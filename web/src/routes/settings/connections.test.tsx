import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import type {
  ConnectBanner,
  ConnectionSource,
  SourceCredential,
} from '../../features/my-connections/api'
import { SIGN_IN_WORDS } from '../../patterns'
import { createAppRouter } from '../../router'

const PAGE = '/settings/connections'
const LIST = '/api/me/connections'

type Handler = (req: Request) => Response | Promise<Response>

const handlers = new Map<string, Handler>()
const mounted: { router?: ReturnType<typeof createAppRouter> } = {}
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
    display_name: id.toUpperCase(),
    summary: '',
    category: 'Other',
    catalog_slug: null,
    has_icon: false,
    can_do: [],
    cannot_do: '',
    example_question: '',
    access_level: 'view',
    attention: null,
    family: null,
    family_label: null,
    user_count: null,
    popular: false,
    offered: true,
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
    display_name: 'Google (BigQuery)',
    summary: 'Query BigQuery data with your own Google account.',
    category: 'Data',
    user_count: null,
    popular: false,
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
  mounted.router = router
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

async function tile(name: string) {
  const link = await screen.findByRole('link', { name })
  return within(link.closest('article') as HTMLElement)
}

const hrefs = (scope: ReturnType<typeof within>) =>
  scope.queryAllByRole('link').map((a: HTMLElement) => a.getAttribute('href'))

const popularityBars = (scope: ReturnType<typeof within>) =>
  scope.queryAllByRole('progressbar', { hidden: true })

describe('/settings/connections', () => {
  it('shows the empty state when no connection is offered', async () => {
    mount()
    const all = await screen.findByRole('link', { name: /^All/ })
    await waitFor(() => expect(within(all).getByText('0')).toBeTruthy())
  })

  it('renders one card for a family of regional sources, counted in Connected and Needs you', async () => {
    mount({
      sources: [
        source('gmail', { display_name: 'Gmail', category: 'Productivity', auth_kind: 'oauth' }),
        source('kbc_eu', {
          display_name: 'Keboola (EU / AWS)',
          family: 'keboola',
          family_label: 'EU / AWS',
          has_secret: true,
          stored: true,
        }),
        source('kbc_us', {
          display_name: 'Keboola (US / AWS)',
          family: 'keboola',
          family_label: 'US / AWS',
          stored: true,
          attention: 'sign_in_again',
        }),
      ],
    })
    const gmail = await tile('Gmail')
    expect(hrefs(gmail)).toContain('/api/mcp/sources/gmail/oauth/authorize')
    expect(screen.getAllByRole('link', { name: 'Keboola projects' })).toHaveLength(1)
    expect(screen.queryByRole('link', { name: 'Keboola (EU / AWS)' })).toBeNull()
    const connected = screen.getByRole('link', { name: /^Connected/ })
    expect(within(connected).getByText('1')).toBeTruthy()
    const needsYou = screen.getByRole('link', { name: /Needs you/ })
    expect(within(needsYou).getByText('1')).toBeTruthy()
    const keboola = await tile('Keboola projects')
    expect(keboola.getByText(SIGN_IN_WORDS.expired)).toBeTruthy()
    expect(keboola.queryByText(SIGN_IN_WORDS.connected)).toBeNull()
    expect(keboola.getByText('1 project connected')).toBeTruthy()
    await userEvent.click(screen.getByRole('link', { name: 'Keboola projects' }))
    expect(await screen.findByRole('heading', { name: 'EU / AWS' })).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'US / AWS' })).toBeTruthy()
  })

  it('says Connected or Sign-in expired on a card and offers its one action', async () => {
    mount({
      sources: [
        source('jira', { has_secret: true, stored: true }),
        source('gh', { auth_kind: 'oauth', stored: true, attention: 'sign_in_again' }),
        source('wiki', { auth_kind: 'oauth' }),
        source('notes'),
        source('kbc_eu', {
          family: 'keboola',
          family_label: 'EU / AWS',
          has_secret: true,
          stored: true,
        }),
        source('kbc_us', {
          family: 'keboola',
          family_label: 'US / AWS',
          has_secret: true,
          stored: true,
        }),
      ],
    })
    const keboola = await tile('Keboola projects')
    expect(keboola.getByText(SIGN_IN_WORDS.connected)).toBeTruthy()
    expect(keboola.getByText('2 projects')).toBeTruthy()

    const jira = await tile('JIRA')
    expect(jira.getByText(SIGN_IN_WORDS.connected)).toBeTruthy()
    expect(jira.queryByRole('button')).toBeNull()

    const gh = await tile('GH')
    expect(gh.getByText(SIGN_IN_WORDS.expired)).toBeTruthy()
    expect(hrefs(gh)).toContain('/api/mcp/sources/gh/oauth/authorize')

    expect(gh.queryByText(SIGN_IN_WORDS.connected)).toBeNull()

    const wiki = await tile('WIKI')
    expect(wiki.queryByText(SIGN_IN_WORDS.needed)).toBeNull()
    expect(wiki.queryByText(SIGN_IN_WORDS.connected)).toBeNull()
    expect(hrefs(wiki)).toContain('/api/mcp/sources/wiki/oauth/authorize')

    const notes = await tile('NOTES')
    await userEvent.click(notes.getByRole('button'))
    const panel = await card('notes')
    expect(panel.getByRole('button', { name: 'Connect' })).toBeTruthy()
  })

  it('shows the popularity bar only from three colleagues up', async () => {
    mount({
      sources: [
        source('jira', { user_count: 3, popular: true }),
        source('wiki', { user_count: null }),
      ],
    })
    expect(popularityBars(await tile('JIRA'))).toHaveLength(1)
    expect(popularityBars(await tile('WIKI'))).toHaveLength(0)
  })

  it('counts only expired sign-ins on the Needs you tab', async () => {
    mount({
      sources: [
        source('jira', { stored: true, attention: 'sign_in_again' }),
        source('gh', { has_secret: true, stored: true, attention: 'setup_incomplete' }),
        source('wiki', { has_secret: true, stored: true }),
      ],
    })
    const tab = await screen.findByRole('link', { name: /Needs you/ })
    expect(await within(tab).findByText('1')).toBeTruthy()
    await userEvent.click(tab)
    await waitFor(() => expect(screen.queryByRole('link', { name: 'WIKI' })).toBeNull())
    expect(screen.queryByRole('link', { name: 'GH' })).toBeNull()
    expect(screen.getByRole('link', { name: 'JIRA' })).toBeTruthy()
  })

  it('lists sources offered to nobody only for admins, below the grid and searchable', async () => {
    mount({
      isAdmin: true,
      sources: [source('jira'), source('draft', { offered: false })],
    })
    await tile('JIRA')
    expect(screen.queryByRole('link', { name: 'DRAFT' })).toBeNull()
    const section = within(document.getElementById('not-offered') as HTMLElement)
    await userEvent.click(section.getByRole('button'))
    expect(await section.findByRole('link', { name: /DRAFT/ })).toHaveAttribute(
      'href',
      '/admin/mcp-sources/draft',
    )
    await userEvent.type(screen.getByRole('searchbox'), 'jira')
    await waitFor(() => expect(document.getElementById('not-offered')).toBeNull())
  })

  it('clears a typed token when the panel switches to another connection', async () => {
    mount({
      entry: `${PAGE}?tool=${encodeURIComponent('source:alpha')}`,
      sources: [source('alpha'), source('beta')],
    })
    const alpha = await card('alpha')
    await userEvent.type(alpha.getByPlaceholderText('Paste your token'), 'tok-alpha')
    await act(() => mounted.router?.navigate({ to: PAGE, search: { tool: 'source:beta' } }))
    const beta = await card('beta')
    expect(beta.getByPlaceholderText('Paste your token')).toHaveValue('')
    await userEvent.click(beta.getByRole('button', { name: 'Connect' }))
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
  })

  it('asks for a token before saving, then saves and refreshes', async () => {
    const state = mount({
      entry: `${PAGE}?source=jira`,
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
    await waitFor(() => expect(jira.getByRole('button', { name: 'Replace token' })).toBeTruthy())
    const put = calls.find((c) => c.method === 'PUT')
    expect(put?.body).toEqual({ value: 'tok-1' })
  })

  it('reports a failed save with its status', async () => {
    mount({
      entry: `${PAGE}?source=jira`,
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
      entry: `${PAGE}?source=jira`,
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
      entry: `${PAGE}?source=jira`,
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
      entry: `${PAGE}?source=jira`,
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
    const dialog = await screen.findByRole('dialog', { name: 'Remove your token for this source?' })
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(jira.queryByRole('button', { name: 'Remove' })).toBeNull())
    expect(jira.getByRole('button', { name: 'Connect' })).toBeTruthy()
  })

  it('disconnects an OAuth connection after confirmation', async () => {
    mount({
      entry: `${PAGE}?source=gh`,
      sources: [source('gh', { auth_kind: 'oauth', has_secret: true, stored: true })],
      overrides: {
        'DELETE /api/mcp/sources/gh/oauth/connection': () => json({ detail: 'gone' }, 404),
      },
    })
    const gh = await card('gh')
    await userEvent.click(gh.getByRole('button', { name: 'Disconnect' }))
    const dialog = await screen.findByRole('dialog', {
      name: 'Disconnect your OAuth connection for this source?',
    })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Disconnect' }))
    expect(await gh.findByText('Disconnect failed (404).')).toBeTruthy()
  })

  it('links admins to a source with no enabled actions', async () => {
    mount({
      isAdmin: true,
      entry: `${PAGE}?source=jira`,
      sources: [source('jira', { source_has_tools: false, access_level: null })],
    })
    const jira = await card('jira')
    expect(hrefs(jira)).toContain('/admin/mcp-sources/jira')
  })

  it('offers only removal to a member who lost the grant', async () => {
    mount({
      entry: `${PAGE}?source=gh`,
      sources: [
        source('gh', {
          has_tools: false,
          has_secret: true,
          stored: true,
          can_act: false,
          attention: 'no_longer_available',
        }),
      ],
    })
    const gh = await card('gh')
    expect(gh.getAllByRole('button')).toHaveLength(1)
    expect(gh.getByRole('button', { name: 'Remove' })).toBeTruthy()
    expect(gh.queryByPlaceholderText('Paste your token')).toBeNull()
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
    mount({
      entry: `${PAGE}?tool=${encodeURIComponent('credential:bigquery')}`,
      credentials: [credential({ required: true })],
    })
    const bq = await card('cred-bigquery')
    expect(bq.getByText(/BigQuery queries are refused until you connect/)).toBeTruthy()
    expect(bq.getByRole('link', { name: 'Connect Google account' }).getAttribute('href')).toBe(
      '/api/source-credentials/bigquery/connect',
    )
    expect(bq.queryByRole('button', { name: 'Disconnect' })).toBeNull()
    expect(screen.queryByText(/No tools are offered to you yet/)).toBeNull()
  })

  it('shows a connected BigQuery account and disconnects it after confirmation', async () => {
    const state = mount({
      entry: `${PAGE}?tool=${encodeURIComponent('credential:bigquery')}`,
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
    expect(bq.getByText('Account: ada@example.com')).toBeTruthy()
    expect(bq.queryByText(/BigQuery queries are refused/)).toBeNull()
    expect(bq.getByRole('link', { name: 'Reconnect' })).toBeTruthy()
    await userEvent.click(bq.getByRole('button', { name: 'Disconnect' }))
    const dialog = await screen.findByRole('dialog', { name: 'Disconnect your account?' })
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Disconnect' }))
    await waitFor(() =>
      expect(bq.getByRole('link', { name: 'Connect Google account' })).toBeTruthy(),
    )
    const del = calls.find((c) => c.method === 'DELETE')
    expect(del?.path).toBe('/api/source-credentials/bigquery')
  })

  it('reports an expired BigQuery account and a failed disconnect', async () => {
    mount({
      entry: `${PAGE}?tool=${encodeURIComponent('credential:bigquery')}`,
      credentials: [credential({ status: 'expired', stored: true, required: true })],
      overrides: {
        'DELETE /api/source-credentials/bigquery': () => json({ detail: 'nope' }, 500),
      },
    })
    const bq = await card('cred-bigquery')
    expect(bq.getByText(/BigQuery queries are refused until you connect/)).toBeTruthy()
    expect(bq.getByRole('link', { name: 'Reconnect' })).toBeTruthy()
    await userEvent.click(bq.getByRole('button', { name: 'Disconnect' }))
    const dialog = await screen.findByRole('dialog', { name: 'Disconnect your account?' })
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
