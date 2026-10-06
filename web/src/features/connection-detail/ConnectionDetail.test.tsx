import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import type { SourceDetail } from './types'

const PATH = '/connections/src1'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const BASE_SOURCE: SourceDetail = {
  id: 'src1',
  name: 'Snowflake Warehouse',
  scope: 'shared',
  auth_kind: null,
  state: null,
  tools: [
    { name: 'list_tables', description: 'List tables', allowed: true, mutating: false },
    { name: 'run_query', description: 'Run a query', allowed: true, mutating: true },
    { name: 'drop_table', description: 'Drop a table', allowed: false, mutating: true },
  ],
}

function source(overrides: Partial<SourceDetail> = {}): SourceDetail {
  return { ...BASE_SOURCE, ...overrides }
}

const ok =
  (s: SourceDetail): Handler =>
  () =>
    json(s)
const failWith =
  (status: number): Handler =>
  () =>
    json({ detail: 'boom' }, status)

function mount(path: string, respond: Handler, detailBack?: { href: string; label: string }) {
  handlers.set('GET /api/mcp/passthrough/sources/src1', respond)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Agnes', brand: 'Agnes' },
    route: path,
    routes: [{ path: '/connections/{source_id}', spa: true, detail_back: detailBack }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('ConnectionDetail — loading and error states', () => {
  it('shows the loading state before the connection resolves', async () => {
    mount(PATH, () => new Promise(() => {}))
    expect(await screen.findByText('Loading connection…')).toBeInTheDocument()
  })

  it('renders not-found for a 404', async () => {
    mount(PATH, failWith(404))
    expect(await screen.findByText('This connection no longer exists.')).toBeInTheDocument()
  })

  it('renders failed for any other error status', async () => {
    mount(PATH, failWith(500))
    expect(await screen.findByText('Failed to load this connection.')).toBeInTheDocument()
  })
})

describe('ConnectionDetail — header', () => {
  it('renders the connection name as the title and falls back to the Library connections', async () => {
    mount(PATH, ok(source()))
    expect(await screen.findByRole('heading', { name: 'Snowflake Warehouse' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'All connections' })).toHaveAttribute(
      'href',
      '/library?section=mcp_source',
    )
  })

  it('links back to the destination the server resolved for connections', async () => {
    mount(PATH, ok(source()), { href: '/marketplace', label: 'Connections' })
    await screen.findByRole('heading', { name: 'Snowflake Warehouse' })
    expect(screen.getByRole('link', { name: 'Connections' })).toHaveAttribute(
      'href',
      '/marketplace',
    )
  })

  it('describes a shared connection as signed in for everyone', async () => {
    mount(PATH, ok(source({ scope: 'shared' })))
    expect(await screen.findByText(/Your workspace is signed in for everyone/)).toBeInTheDocument()
  })

  it('describes a personal connection as running on your own sign-in', async () => {
    mount(PATH, ok(source({ scope: 'per_user' })))
    expect(await screen.findByText(/It runs on your own sign-in/)).toBeInTheDocument()
  })

  it('sets document.title in the legacy "<name> — Connection — <instance>" format', async () => {
    mount(PATH, ok(source()))
    await screen.findByRole('heading', { name: 'Snowflake Warehouse' })
    await waitFor(() => expect(document.title).toBe('Snowflake Warehouse — Connection — Agnes'))
  })
})

describe('ConnectionDetail — Your sign-in', () => {
  it('omits the sign-in section for a shared connection', async () => {
    mount(PATH, ok(source({ scope: 'shared' })))
    await screen.findByRole('heading', { name: 'Snowflake Warehouse' })
    expect(screen.queryByText('Your sign-in')).not.toBeInTheDocument()
  })

  it('shows Connected with a manage-sign-in link when the caller is signed in', async () => {
    mount(PATH, ok(source({ scope: 'per_user', state: 'connected' })))
    expect(await screen.findByText('Connected')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Manage your sign-in' })).toHaveAttribute(
      'href',
      '/me/connections',
    )
  })

  it('shows an expired warning with a sign-in-again link', async () => {
    mount(PATH, ok(source({ scope: 'per_user', state: 'expired' })))
    expect(await screen.findByText('Sign-in expired')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Sign in again' })).toHaveAttribute(
      'href',
      '/me/connections',
    )
  })

  it('shows a sign-in-needed warning when the caller has never connected', async () => {
    mount(PATH, ok(source({ scope: 'per_user', state: null })))
    expect(await screen.findByText('Sign in needed')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/me/connections')
  })
})

describe('ConnectionDetail — Tools', () => {
  it('renders every tool with its status badge', async () => {
    mount(PATH, ok(source()))
    await screen.findByText('list_tables')
    const tools = document.getElementById('conn-tools') as HTMLElement
    expect(within(tools).getByText('list_tables')).toBeInTheDocument()
    expect(within(tools).getByText('Read-only')).toBeInTheDocument()
    expect(within(tools).getByText('run_query')).toBeInTheDocument()
    expect(within(tools).getByText('Can change data')).toBeInTheDocument()
    expect(within(tools).getByText('drop_table')).toBeInTheDocument()
    expect(within(tools).getByText('Writes not allowed')).toBeInTheDocument()
  })

  it('notes that blocked tools cannot be called when any tool is disallowed', async () => {
    mount(PATH, ok(source()))
    expect(await screen.findByText(/Your agents cannot call a tool marked/)).toBeInTheDocument()
  })

  it('omits the blocked-tools note when every tool is allowed', async () => {
    mount(
      PATH,
      ok(
        source({
          tools: [
            { name: 'list_tables', description: 'List tables', allowed: true, mutating: false },
          ],
        }),
      ),
    )
    await screen.findByText('list_tables')
    expect(screen.queryByText(/Your agents cannot call a tool marked/)).not.toBeInTheDocument()
  })

  it('shows the empty state when the connection offers no tools', async () => {
    mount(PATH, ok(source({ tools: [] })))
    expect(await screen.findByText('This connection offers no tools.')).toBeInTheDocument()
  })
})

describe('ConnectionDetail — Facts', () => {
  it('counts only allowed tools and shows the blocked count separately', async () => {
    mount(PATH, ok(source()))
    const facts = (await screen.findByRole('heading', { name: 'Facts' })).closest(
      '#conn-facts',
    ) as HTMLElement
    expect(within(facts).getByText('Tools').nextElementSibling).toHaveTextContent('2')
    expect(within(facts).getByText('Writes not allowed').nextElementSibling).toHaveTextContent('1')
  })

  it('omits the Writes not allowed fact when nothing is blocked', async () => {
    mount(
      PATH,
      ok(
        source({
          tools: [
            { name: 'list_tables', description: 'List tables', allowed: true, mutating: false },
          ],
        }),
      ),
    )
    const facts = (await screen.findByRole('heading', { name: 'Facts' })).closest(
      '#conn-facts',
    ) as HTMLElement
    expect(within(facts).queryByText('Writes not allowed')).not.toBeInTheDocument()
  })

  it('labels a shared connection as shared and counts allowed writes', async () => {
    mount(PATH, ok(source({ scope: 'shared' })))
    const facts = (await screen.findByRole('heading', { name: 'Facts' })).closest(
      '#conn-facts',
    ) as HTMLElement
    expect(within(facts).getByText('Sign-in').nextElementSibling).toHaveTextContent(
      'Shared by your workspace',
    )
    expect(within(facts).getByText('Can change data').nextElementSibling).toHaveTextContent('1')
  })

  it('labels a personal connection as your own and shows None when nothing writes', async () => {
    mount(
      PATH,
      ok(
        source({
          scope: 'per_user',
          state: 'connected',
          tools: [
            { name: 'list_tables', description: 'List tables', allowed: true, mutating: false },
          ],
        }),
      ),
    )
    const facts = (await screen.findByRole('heading', { name: 'Facts' })).closest(
      '#conn-facts',
    ) as HTMLElement
    expect(within(facts).getByText('Sign-in').nextElementSibling).toHaveTextContent('Your own')
    expect(within(facts).getByText('Can change data').nextElementSibling).toHaveTextContent('None')
  })
})

describe('ConnectionDetail — Access', () => {
  it('explains that an admin decides which connections a group gets', async () => {
    mount(PATH, ok(source()))
    const access = (await screen.findByRole('heading', { name: 'Access' })).closest(
      '#conn-access',
    ) as HTMLElement
    expect(within(access).getByText(/An admin decides which connections/)).toBeInTheDocument()
  })
})
