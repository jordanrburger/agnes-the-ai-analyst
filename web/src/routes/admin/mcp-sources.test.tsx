import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import { lastCheckView } from '../../features/mcp-sources/status'
import type { MCPSource } from '../../features/mcp-sources/types'
import { toastShown } from '../../test-toasts'

// Rendered at its real route so the recomposed page — hooks plus one
// <IndexPage> — is exercised exactly as production mounts it (see
// features/knowledge-digests/KnowledgeDigestsPage.test.tsx for the same pattern).
const PILOT = '/admin/mcp-sources'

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

const STDIO_SOURCE = {
  id: 's1',
  name: 'Local tools',
  transport: 'stdio',
  command: 'my-mcp-server',
  args: ['--flag'],
  env: {},
  url: null,
  auth_method: null,
  auth_secret_env: null,
  enabled: true,
  scope: 'shared',
  connect_hint: null,
  has_vault_secret: false,
  vault_secret_updated_at: null,
  url_policy_verdict: null,
  tool_count: 3,
  enabled_tool_count: 3,
  has_credential: false,
  possible_duplicate: false,
  catalog_slug: null,
  catalog_icon_name: null,
  created_at: null,
  updated_at: null,
}
const HTTP_SOURCE = {
  ...STDIO_SOURCE,
  id: 's2',
  name: 'Remote API',
  transport: 'http',
  command: null,
  url: 'https://mcp.example.com',
  enabled: false,
  has_vault_secret: true,
  has_credential: true,
  tool_count: 0,
  enabled_tool_count: 0,
}
const SOURCES = [STDIO_SOURCE, HTTP_SOURCE]

function rowOf(name: string) {
  return screen.getByText(name).closest('tr') as HTMLElement
}

function mount(overrides: Record<string, Handler> = {}, path = PILOT) {
  handlers.set('GET /api/admin/mcp-sources', () => json(SOURCES))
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
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('MCPSourcesPage', () => {
  it('renders one row per source with the legacy columns', async () => {
    mount()
    await screen.findByText('Local tools')
    expect(screen.getByText('stdio')).toHaveClass('transport-pill', 'transport-stdio')
    expect(screen.getByText('http')).toHaveClass('transport-pill', 'transport-http')
    expect(screen.getByText('my-mcp-server --flag')).toBeInTheDocument()
    expect(screen.getByText('https://mcp.example.com')).toBeInTheDocument()
    expect(screen.getByText('3')).toHaveClass('tool-count')
    expect(within(rowOf('Local tools')).queryByText('Ready')).toBeNull()
    expect(within(rowOf('Remote API')).getByText('Disabled')).toBeInTheDocument()
    expect(screen.getByText('vault')).toHaveClass('secret-pill')
  })

  it.each([
    ['an enabled source with tools', {}, null],
    [
      'an enabled source with no tools and no auth',
      { tool_count: 0, enabled_tool_count: 0 },
      'Needs setup',
    ],
    [
      'a source whose tools are all disabled',
      { tool_count: 3, enabled_tool_count: 0 },
      'Needs setup',
    ],
    [
      'a bearer source with no credential',
      { tool_count: 0, enabled_tool_count: 0, auth_method: 'bearer', has_credential: false },
      'Needs auth',
    ],
    [
      'a bearer source with a credential but no tools yet',
      { tool_count: 0, enabled_tool_count: 0, auth_method: 'bearer', has_credential: true },
      'Needs setup',
    ],
    [
      'a bearer source whose token comes from the environment',
      { auth_method: 'bearer', has_vault_secret: false, has_credential: true },
      null,
    ],
    [
      'an OAuth source nobody has connected',
      { tool_count: 0, enabled_tool_count: 0, auth_method: 'oauth' },
      'Needs auth',
    ],
    [
      'a source the URL policy would refuse',
      { url_policy_verdict: { verdict: 'would_refuse', reasons: ['private address'] } },
      'URL refused',
    ],
    ['a disabled source', { enabled: false }, 'Disabled'],
  ])('derives the status label for %s', async (_name, patch, label) => {
    mount({ 'GET /api/admin/mcp-sources': () => json([{ ...STDIO_SOURCE, ...patch }]) })
    await screen.findByText('Local tools')
    const row = rowOf('Local tools')
    if (label === null) expect(within(row).queryByText('Ready')).toBeNull()
    else expect(within(row).getByText(label)).toBeInTheDocument()
  })

  it('renders the last check and creator columns', async () => {
    const DOCS_SEARCH = {
      ...STDIO_SOURCE,
      id: 's3',
      name: 'Docs search',
      last_check: {
        available: true,
        checked_at: new Date(Date.now() - 5 * 3600 * 1000).toISOString(),
        outcome: 'reachable',
      },
    }
    mount({
      'GET /api/admin/mcp-sources': () =>
        json([
          {
            ...STDIO_SOURCE,
            last_check: {
              available: true,
              checked_at: new Date(Date.now() - 2 * 3600 * 1000 - 60 * 1000).toISOString(),
              outcome: 'unreachable',
              ok_at: null,
              error: {
                at: null,
                phase: 'connect',
                class: 'gaierror',
                http_status: null,
                message: null,
              },
            },
            created_by: {
              kind: 'user',
              id: 'u1',
              display: 'ada@example.com',
              label: null,
              funded_by: null,
            },
          },
          { ...HTTP_SOURCE, last_check: { available: false }, created_by: null },
          DOCS_SEARCH,
        ]),
    })
    await screen.findByText('Local tools')
    expect(screen.getByText('Last check')).toBeInTheDocument()
    expect(screen.getByText('Created by')).toBeInTheDocument()
    const local = within(rowOf('Local tools'))
    expect(local.getByText('Failed · 2 h ago — could not connect (gaierror)')).toBeInTheDocument()
    expect(local.getByText('ada@example.com')).toBeInTheDocument()
    expect(local.queryByText('Connected')).toBeNull()
    const remote = within(rowOf('Remote API'))
    expect(remote.getByText('Unavailable')).toBeInTheDocument()
    expect(remote.getByText('unknown')).toBeInTheDocument()
    expect(
      within(rowOf('Docs search')).getByText(
        lastCheckView(DOCS_SEARCH as unknown as MCPSource).text,
      ),
    ).toBeInTheDocument()
  })

  it('flags a source that shares its endpoint and says so above the table', async () => {
    mount({
      'GET /api/admin/mcp-sources': () =>
        json([
          { ...HTTP_SOURCE, enabled: true, possible_duplicate: true },
          { ...STDIO_SOURCE, id: 's3', name: 'Remote API 2', possible_duplicate: true },
          STDIO_SOURCE,
        ]),
    })
    await screen.findByText('Local tools')
    expect(within(rowOf('Remote API')).getByText('Possible duplicate')).toBeInTheDocument()
    expect(within(rowOf('Local tools')).queryByText('Possible duplicate')).toBeNull()
    expect(screen.getByText(/2 sources point at the same endpoint/)).toBeInTheDocument()
  })

  it('shows no duplicate banner when no source shares an endpoint', async () => {
    mount()
    await screen.findByText('Local tools')
    expect(screen.queryByText(/point at the same endpoint/)).toBeNull()
  })

  it('shows the vendor logo for a catalog source and initials for any other', async () => {
    mount({
      'GET /api/admin/mcp-sources': () =>
        json([{ ...STDIO_SOURCE, catalog_slug: 'linear', name: 'linear' }, HTTP_SOURCE]),
    })
    await screen.findByText('Remote API')
    const logo = within(rowOf('linear')).getByRole('presentation', { hidden: true })
    expect(logo).toHaveAttribute('src', '/static/icons/mcp/linear.svg')
    expect(within(rowOf('Remote API')).getByText('RA')).toBeInTheDocument()
  })

  it('mentions the instance brand in the subtitle, like the legacy page', async () => {
    mount()
    await screen.findByText('Local tools')
    expect(
      screen.getByText(/Inbound Model Context Protocol servers Agnes connects to/),
    ).toBeInTheDocument()
  })

  it('shows the empty state with a single way to connect a source', async () => {
    mount({ 'GET /api/admin/mcp-sources': () => json([]) })
    await screen.findByText('No MCP sources yet')
    expect(screen.getAllByRole('button', { name: '+ Connect an MCP server' })).toHaveLength(1)
  })

  it('offers the connect button in the toolbar once sources exist, and not twice', async () => {
    mount()
    await screen.findByText('Local tools')
    expect(screen.getAllByRole('button', { name: '+ Connect an MCP server' })).toHaveLength(1)
    expect(screen.queryByText('No MCP sources yet')).toBeNull()
  })

  it('opens the catalog from the toolbar button', async () => {
    mount({ 'GET /api/admin/mcp-catalog': () => json({ entries: [] }) })
    await screen.findByText('Local tools')
    await userEvent.click(screen.getByRole('button', { name: '+ Connect an MCP server' }))
    expect(await screen.findByRole('dialog', { name: 'Connect an MCP server' })).toBeInTheDocument()
  })

  it('opens the catalog from the empty-state button', async () => {
    mount({
      'GET /api/admin/mcp-sources': () => json([]),
      'GET /api/admin/mcp-catalog': () => json({ entries: [] }),
    })
    await screen.findByText('No MCP sources yet')
    await userEvent.click(screen.getByRole('button', { name: '+ Connect an MCP server' }))
    expect(await screen.findByRole('dialog', { name: 'Connect an MCP server' })).toBeInTheDocument()
  })

  it('links the empty state to the guided builder for a server that is not in the catalog', async () => {
    mount({ 'GET /api/admin/mcp-sources': () => json([]) })
    await screen.findByText('No MCP sources yet')
    expect(screen.getByRole('link', { name: 'add one by its URL' })).toHaveAttribute(
      'href',
      '/admin/mcp-sources/new?from=admin',
    )
  })

  it('closes the panel on Escape and drops ?add=1 from the address', async () => {
    mount({ 'GET /api/admin/mcp-catalog': () => json({ entries: [] }) }, `${PILOT}?add=1`)
    await screen.findByRole('dialog', { name: 'Connect an MCP server' })
    await userEvent.keyboard('{Escape}')
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: 'Connect an MCP server' })).toBeNull(),
    )
    await screen.findByText('Local tools')
  })

  it('opens the catalog straight from a ?add=1 link', async () => {
    mount({ 'GET /api/admin/mcp-catalog': () => json({ entries: [] }) }, `${PILOT}?add=1`)
    expect(await screen.findByRole('dialog', { name: 'Connect an MCP server' })).toBeInTheDocument()
  })

  it('does not load the catalog until the panel opens', async () => {
    mount()
    await screen.findByText('Local tools')
    expect(calls.some((c) => c.path === '/api/admin/mcp-catalog')).toBe(false)
  })

  it('shows the no-match row when the filter excludes everything', async () => {
    mount()
    await screen.findByText('Local tools')
    await userEvent.type(screen.getByLabelText('Filter by name, transport, or URL'), 'zzz')
    expect(screen.getByText('No matches for "zzz"').closest('[data-state-kind]')).toHaveAttribute(
      'data-state-kind',
      'nothing_found',
    )
    expect(screen.queryByText('No MCP sources yet')).toBeNull()
  })

  it('filters client-side on name, transport, url and command', async () => {
    mount()
    await screen.findByText('Local tools')
    await userEvent.type(screen.getByLabelText('Filter by name, transport, or URL'), 'example.com')
    expect(screen.queryByText('Local tools')).toBeNull()
    expect(screen.getByText('Remote API')).toBeInTheDocument()
  })

  it('toggles a source and reports it, like the legacy page', async () => {
    mount({
      'PUT /api/admin/mcp-sources/s1': () => json({ ...STDIO_SOURCE, enabled: false }),
    })
    await screen.findByText('Local tools')
    await userEvent.click(within(rowOf('Local tools')).getByRole('button', { name: 'Disable' }))
    await screen.findByText('Source disabled')
    const put = calls.find((c) => c.method === 'PUT' && c.path === '/api/admin/mcp-sources/s1')
    expect(put?.body).toEqual({ enabled: false })
  })

  it('keeps the toggle disabled until the list shows the new status', async () => {
    let finishRefetch: ((r: Response) => void) | undefined
    let listCalls = 0
    mount({
      'GET /api/admin/mcp-sources': () => {
        listCalls += 1
        if (listCalls === 1) return json(SOURCES)
        return new Promise<Response>((resolve) => {
          finishRefetch = resolve
        })
      },
      'PUT /api/admin/mcp-sources/s1': () => json({ ...STDIO_SOURCE, enabled: false }),
    })
    await screen.findByText('Local tools')
    const toggle = within(rowOf('Local tools')).getByRole('button', { name: 'Disable' })
    await userEvent.click(toggle)
    await screen.findByText('Source disabled')
    expect(toggle).toBeDisabled()

    finishRefetch?.(json([{ ...STDIO_SOURCE, enabled: false }, HTTP_SOURCE]))
    const reversed = await within(rowOf('Local tools')).findByRole('button', { name: 'Enable' })
    await waitFor(() => expect(reversed).toBeEnabled())
  })

  it('reports a failed toggle with the server detail', async () => {
    mount({
      'PUT /api/admin/mcp-sources/s1': () => json({ detail: 'boom' }, 400),
    })
    await screen.findByText('Local tools')
    await userEvent.click(within(rowOf('Local tools')).getByRole('button', { name: 'Disable' }))
    await screen.findByText(
      'Update failed: The server did not accept that. Check what you entered and try again.',
    )
  })

  it('deletes after confirmation and reports it', async () => {
    mount({ 'DELETE /api/admin/mcp-sources/s1': () => new Response(null, { status: 204 }) })
    await screen.findByText('Local tools')
    await userEvent.click(within(rowOf('Local tools')).getByRole('button', { name: 'Delete' }))
    expect(
      screen.getByText('Remove "Local tools" and all its registered tools?'),
    ).toBeInTheDocument()
    const dialog = screen.getByRole('dialog', { name: 'Delete MCP source?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await screen.findByText('MCP source deleted')
    expect(calls.some((c) => c.method === 'DELETE' && c.path === '/api/admin/mcp-sources/s1')).toBe(
      true,
    )
  })

  it('disables the confirm button while the delete request is in flight', async () => {
    let finishDelete: ((r: Response) => void) | undefined
    mount({
      'DELETE /api/admin/mcp-sources/s1': () =>
        new Promise<Response>((resolve) => {
          finishDelete = resolve
        }),
    })
    await screen.findByText('Local tools')
    await userEvent.click(within(rowOf('Local tools')).getByRole('button', { name: 'Delete' }))
    const dialog = screen.getByRole('dialog', { name: 'Delete MCP source?' })
    const confirm = within(dialog).getByRole('button', { name: 'Delete' })
    await userEvent.click(confirm)
    await waitFor(() => expect(confirm).toBeDisabled())

    finishDelete?.(new Response(null, { status: 204 }))
    await screen.findByText('MCP source deleted')
  })

  it('reports a failed delete with the server detail', async () => {
    mount({ 'DELETE /api/admin/mcp-sources/s1': () => json({ detail: 'in use' }, 409) })
    await screen.findByText('Local tools')
    await userEvent.click(within(rowOf('Local tools')).getByRole('button', { name: 'Delete' }))
    const dialog = screen.getByRole('dialog', { name: 'Delete MCP source?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await screen.findByText('Delete failed: in use')
  })

  it('shows the legacy failure text and toast when the list request fails', async () => {
    mount({ 'GET /api/admin/mcp-sources': () => json({ detail: 'boom' }, 500) })
    await screen.findByText('Failed to load: boom')
    await toastShown(
      'Failed to load sources: Something went wrong on the server. Reload the page and try again.',
      'error',
    )
  })

  it('links Name and Detail to the source detail page', async () => {
    mount()
    await screen.findByText('Local tools')
    const row = rowOf('Local tools')
    expect(within(row).getByRole('link', { name: 'Local tools' })).toHaveAttribute(
      'href',
      '/admin/mcp-sources/s1',
    )
    expect(within(row).getByRole('link', { name: 'Detail' })).toHaveAttribute(
      'href',
      '/admin/mcp-sources/s1',
    )
  })
})
