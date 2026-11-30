import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import { toastShown } from '../../test-toasts'

const PAGE = '/admin/mcp-sources/s1'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; search: string; body: unknown }[] = []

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

const SOURCE = {
  id: 's1',
  name: 'Linear',
  transport: 'http',
  url: 'https://mcp.example.com',
  command: null,
  args: [],
  env: {},
  auth_method: 'bearer',
  auth_secret_env: null,
  scope: 'shared',
  enabled: true,
  editable: true,
  has_vault_secret: false,
  has_env_secret: false,
  has_credential: false,
  vault_secret_updated_at: null,
  per_user_secrets: [],
  grants: [],
  partial_grants: [],
  possible_duplicate: false,
  url_policy_verdict: null,
  oauth_client: null,
  connect_hint: null,
  connect_result: null,
  catalog_slug: null,
  catalog_icon_name: null,
  purchased_access_id: null,
  last_check: null,
  tool_count: 0,
  enabled_tool_count: 0,
  tools: [],
  created_at: '2026-10-01T08:00:00Z',
  created_by: 'admin@example.com',
  updated_at: '2026-10-01T08:00:00Z',
}

const PROPOSAL = {
  name: 'list_issues',
  suggested_mode: 'passthrough',
  description: 'List issues',
  input_schema: { type: 'object' },
  read_only: true,
}

function mount(overrides: Record<string, Handler> = {}, entry: string = PAGE) {
  handlers.set('GET /api/admin/mcp-sources/s1', () => json(SOURCE))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('McpSourceDetailRoute', () => {
  it('renders the header slots and the configuration reference', async () => {
    mount()
    await screen.findByRole('heading', { name: 'Linear' })
    expect(screen.getByText('MCP source')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /All MCP sources/ })).toHaveAttribute(
      'href',
      '/admin/mcp-sources',
    )
    expect(screen.getByText('http · mcp.example.com')).toBeInTheDocument()
    expect(screen.getByText('Needs auth')).toBeInTheDocument()
    const band = screen.getByLabelText('At a glance')
    expect(within(band).getByText('0 tools')).toBeInTheDocument()
    expect(within(band).getByText('API token')).toBeInTheDocument()
    expect(within(band).getByText('Shared')).toBeInTheDocument()
    const config = screen.getByText('Configuration').closest('section') as HTMLElement
    expect(within(config).getByText('Transport')).toBeInTheDocument()
    expect(within(config).queryByText('Name')).not.toBeInTheDocument()
    expect(screen.getByText('Vault secret')).toBeInTheDocument()
    const toggle = screen.getByRole('button', { name: 'Advanced settings' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('form', { name: 'Advanced settings' })).not.toBeInTheDocument()
    await userEvent.click(toggle)
    expect(screen.getByRole('form', { name: 'Advanced settings' })).toBeInTheDocument()
  })

  it('shows who the source is enabled for and whether writes are allowed, with Edit', async () => {
    mount({
      'GET /api/admin/mcp-sources/s1/member-access': () =>
        json({ source_id: 's1', enabled: true, group_ids: ['g1'], allow_writes: false }),
      'GET /api/admin/groups': () => json([{ id: 'g1', name: 'eng', display_name: 'Engineering' }]),
    })
    expect(await screen.findByText('Member Access')).toBeInTheDocument()
    expect(await screen.findByText('Engineering')).toBeInTheDocument()
    expect(screen.getByText('Write tools are off.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Edit' })).toHaveAttribute(
      'href',
      '/admin/mcp-sources/s1/edit',
    )
  })

  it('says nobody can connect when Member Access is off', async () => {
    mount({
      'GET /api/admin/mcp-sources/s1/member-access': () =>
        json({ source_id: 's1', enabled: false, group_ids: [], allow_writes: false }),
    })
    expect(await screen.findByText(/Not enabled for anyone yet/)).toBeInTheDocument()
  })

  it('links Edit in builder from the header', async () => {
    mount()
    await screen.findByRole('heading', { name: 'Linear' })
    expect(screen.getByRole('link', { name: 'Edit in builder' })).toHaveAttribute(
      'href',
      '/admin/mcp-sources/s1/edit',
    )
    await userEvent.click(screen.getByRole('button', { name: 'More actions for Linear' }))
    expect(screen.queryByRole('menuitem', { name: 'Edit in builder' })).not.toBeInTheDocument()
  })

  const LISTER = {
    tool_id: 's1__list_data_apps',
    original_name: 'list_data_apps',
    exposed_name: 'list_data_apps',
    enabled: true,
    mutating: false,
    pii_fields: [],
    input_schema: { type: 'object' },
  }
  const publishLink = () =>
    screen
      .queryAllByRole('link')
      .find((link) => link.getAttribute('href') === '/admin/linked-apps?source=s1')

  it('links a server that lists apps to its apps on Publish apps', async () => {
    mount({ 'GET /api/admin/mcp-sources/s1': () => json({ ...SOURCE, tools: [LISTER] }) })
    await screen.findByRole('heading', { name: 'Linear' })
    await waitFor(() => expect(publishLink()).toBeDefined())
  })

  it('offers no publish link when the server lists no apps or its lister is off', async () => {
    mount({
      'GET /api/admin/mcp-sources/s1': () =>
        json({ ...SOURCE, tools: [{ ...LISTER, enabled: false }] }),
    })
    await screen.findByRole('heading', { name: 'Linear' })
    expect(publishLink()).toBeUndefined()
  })

  it('deletes the source after confirming and returns to the list', async () => {
    mount({
      'DELETE /api/admin/mcp-sources/s1': () => json({ ok: true }),
      'GET /api/admin/mcp-sources': () => json({ sources: [] }),
    })
    await screen.findByRole('heading', { name: 'Linear' })
    await userEvent.click(screen.getByRole('button', { name: 'More actions for Linear' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Delete source' }))
    const dialog = await screen.findByRole('dialog', { name: 'Delete MCP source?' })
    expect(within(dialog).getByText(/Remove "Linear" and all its registered tools/)).toBeVisible()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await toastShown('MCP source deleted')
    expect(calls.some((c) => c.method === 'DELETE' && c.path === '/api/admin/mcp-sources/s1')).toBe(
      true,
    )
  })

  it('clears the vault secret from the actions menu after confirming', async () => {
    mount({
      'GET /api/admin/mcp-sources/s1': () => json({ ...SOURCE, has_vault_secret: true }),
      'DELETE /api/admin/mcp-sources/s1/secret': () => json({ ok: true }),
    })
    await screen.findByRole('heading', { name: 'Linear' })
    await userEvent.click(screen.getByRole('button', { name: 'More actions for Linear' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Clear vault secret' }))
    await userEvent.click(
      within(await screen.findByRole('dialog', { name: 'Clear vault secret?' })).getByRole(
        'button',
        { name: 'Clear' },
      ),
    )
    await toastShown('Vault secret cleared')
  })

  it('tests the connection and announces the result', async () => {
    mount({
      'POST /api/admin/mcp-sources/s1/test': () => json({ ok: true, tool_count: 3 }),
    })
    await screen.findByRole('heading', { name: 'Linear' })
    await userEvent.click(screen.getByRole('button', { name: 'Test connection' }))
    await toastShown('OK — discovered 3 tool(s).')
  })

  it('introspects and saves the selected tools', async () => {
    mount({
      'POST /api/admin/mcp-sources/s1/classify': () =>
        json({
          proposals: [
            {
              name: 'list_issues',
              suggested_mode: 'passthrough',
              description: 'List issues',
              input_schema: { type: 'object' },
              read_only: true,
            },
          ],
        }),
      'POST /api/admin/mcp-tools': () => json({ tool_id: 's1__list_issues' }),
    })
    await screen.findByRole('heading', { name: 'Linear' })
    await userEvent.click(screen.getByRole('button', { name: 'Introspect now' }))
    await screen.findByText('list_issues')
    await userEvent.click(screen.getByRole('button', { name: 'Save selected tools' }))
    await waitFor(() =>
      expect(
        calls.find((c) => c.method === 'POST' && c.path === '/api/admin/mcp-tools')?.body,
      ).toMatchObject({
        tool_id: 's1__list_issues',
        exposed_name: 'linear_list_issues',
        mode: 'passthrough',
        mutating: false,
      }),
    )
    await toastShown('Saved 1 tool(s).')
  })

  it('keeps the selections when a tool fails to save', async () => {
    mount({
      'POST /api/admin/mcp-sources/s1/classify': () => json({ proposals: [PROPOSAL] }),
      'POST /api/admin/mcp-tools': () => json({ detail: 'exposed name taken' }, 409),
    })
    await screen.findByRole('heading', { name: 'Linear' })
    await userEvent.click(screen.getByRole('button', { name: 'Introspect now' }))
    const name = await screen.findByRole('textbox', { name: 'Exposed name for list_issues' })
    await userEvent.clear(name)
    await userEvent.type(name, 'issues')
    await userEvent.click(screen.getByRole('button', { name: 'Save selected tools' }))
    expect(await screen.findByText(/1 tool failed: list_issues/)).toBeInTheDocument()
    expect(name).toHaveValue('issues')
  })

  it('asks before re-introspecting over unsaved selections', async () => {
    mount({
      'POST /api/admin/mcp-sources/s1/classify': () => json({ proposals: [PROPOSAL] }),
    })
    await screen.findByRole('heading', { name: 'Linear' })
    await userEvent.click(screen.getByRole('button', { name: 'Introspect now' }))
    const name = await screen.findByRole('textbox', { name: 'Exposed name for list_issues' })
    await userEvent.clear(name)
    await userEvent.type(name, 'issues')
    const classifyCalls = () => calls.filter((c) => c.path.endsWith('/classify')).length
    await userEvent.click(screen.getByRole('button', { name: 'Introspect now' }))
    expect(await screen.findByText('Discard tool selections?')).toBeInTheDocument()
    await userEvent.click(
      within(screen.getByRole('dialog', { name: 'Discard tool selections?' })).getByRole('button', {
        name: 'Cancel',
      }),
    )
    expect(classifyCalls()).toBe(1)
    expect(name).toHaveValue('issues')
    await userEvent.click(screen.getByRole('button', { name: 'Introspect now' }))
    await userEvent.click(
      within(await screen.findByRole('dialog', { name: 'Discard tool selections?' })).getByRole(
        'button',
        { name: 'Introspect' },
      ),
    )
    await waitFor(() => expect(classifyCalls()).toBe(2))
    expect(
      await screen.findByRole('textbox', { name: 'Exposed name for list_issues' }),
    ).not.toHaveValue('issues')
  })

  it('refuses to save when every tool is skipped', async () => {
    mount({
      'POST /api/admin/mcp-sources/s1/classify': () => json({ proposals: [PROPOSAL] }),
    })
    await screen.findByRole('heading', { name: 'Linear' })
    await userEvent.click(screen.getByRole('button', { name: 'Introspect now' }))
    await screen.findByText('list_issues')
    await userEvent.click(screen.getByRole('radio', { name: 'skip' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save selected tools' }))
    expect(
      await screen.findByText('Choose a mode other than skip for at least one tool.'),
    ).toBeInTheDocument()
    expect(calls.some((c) => c.path === '/api/admin/mcp-tools')).toBe(false)
  })

  it('replaces a Google sign-in client with an agent client, keeping its scopes and later its secret', async () => {
    const user = userEvent.setup()
    const signIn = {
      source_id: 's1',
      issuer: 'https://accounts.google.com',
      client_id: 'signin.apps.googleusercontent.com',
      has_client_secret: true,
      authorization_endpoint: 'https://accounts.google.com/o/oauth2/v2/auth',
      token_endpoint: 'https://oauth2.googleapis.com/token',
      scopes: 'https://www.googleapis.com/auth/gmail.readonly',
      google_sign_in_client: true,
      redirect_uri: 'https://agnes.example/api/mcp/oauth-client/callback',
    }
    let stored = signIn
    const google = () => ({
      ...SOURCE,
      auth_method: 'oauth',
      scope: 'per_user',
      url: 'https://gmailmcp.googleapis.com/mcp/v1',
      oauth_client: stored,
    })
    mount({
      'GET /api/admin/mcp-sources/s1': () => json(google()),
      'PUT /api/admin/mcp-sources/s1/oauth/client': async (req) => {
        const body = (await req.json()) as { client_id: string; scopes?: string }
        stored = {
          ...stored,
          client_id: body.client_id,
          scopes: body.scopes ?? '',
          google_sign_in_client: false,
        }
        return json(stored)
      },
    })
    const fix = await screen.findAllByRole('button', { name: 'Enter manually instead' })
    expect(fix).toHaveLength(2)
    await user.click(fix[0]!)
    await user.type(screen.getByLabelText(/^Client ID/), 'agent.apps.googleusercontent.com')
    await user.type(screen.getByLabelText(/^Client secret/), 'agent-secret')
    await user.click(screen.getByRole('button', { name: 'Save manual client' }))
    await waitFor(() =>
      expect(screen.getAllByRole('button', { name: 'Enter manually instead' })).toHaveLength(1),
    )
    const puts = () => calls.filter((c) => c.method === 'PUT' && c.path.endsWith('/oauth/client'))
    expect(puts()[0]?.body).toEqual({
      client_id: 'agent.apps.googleusercontent.com',
      client_secret: 'agent-secret',
      authorization_endpoint: 'https://accounts.google.com/o/oauth2/v2/auth',
      token_endpoint: 'https://oauth2.googleapis.com/token',
      issuer: 'https://accounts.google.com',
      scopes: 'https://www.googleapis.com/auth/gmail.readonly',
    })

    await user.click(screen.getByRole('button', { name: 'Enter manually instead' }))
    await user.type(screen.getByLabelText(/^Client ID/), 'agent.apps.googleusercontent.com')
    await user.type(screen.getByLabelText(/^Scopes/), ' openid')
    await user.click(screen.getByRole('button', { name: 'Save manual client' }))
    await waitFor(() => expect(puts()).toHaveLength(2))
    expect(puts()[1]?.body).not.toHaveProperty('client_secret')
    expect(puts()[1]?.body).toMatchObject({
      scopes: 'https://www.googleapis.com/auth/gmail.readonly openid',
    })
  })

  it('announces a failed OAuth connect resolved by the server', async () => {
    mount(
      {
        'GET /api/admin/mcp-sources/s1': (req) =>
          new URL(req.url).searchParams.get('connect_error')
            ? json({
                ...SOURCE,
                connect_result: { connected: false, error: 'The provider refused the request.' },
              })
            : json(SOURCE),
      },
      `${PAGE}?connect_error=access_denied`,
    )
    await toastShown('Connect failed: The provider refused the request.')
    expect(
      calls.some(
        (c) => c.path === '/api/admin/mcp-sources/s1' && c.search.includes('access_denied'),
      ),
    ).toBe(true)
  })
})
