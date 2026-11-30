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
    {
      name: 'list_tables',
      description: 'List tables',
      allowed: true,
      agents_allowed: true,
      mutating: false,
    },
    {
      name: 'run_query',
      description: 'Run a query',
      allowed: true,
      agents_allowed: true,
      mutating: true,
    },
    {
      name: 'drop_table',
      description: 'Drop a table',
      allowed: false,
      agents_allowed: false,
      mutating: true,
    },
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
    expect(await screen.findByText(/Couldn't load this connection\./)).toBeInTheDocument()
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
    mount(PATH, ok(source()), { href: '/marketplace', label: 'All connections' })
    await screen.findByRole('heading', { name: 'Snowflake Warehouse' })
    expect(screen.getByRole('link', { name: 'All connections' })).toHaveAttribute(
      'href',
      '/marketplace',
    )
  })

  it('describes a shared connection as signed in for everyone', async () => {
    mount(PATH, ok(source({ scope: 'shared' })))
    expect(
      await screen.findByText(
        'An external system your agents can use. Your workspace is signed in for everyone.',
      ),
    ).toBeInTheDocument()
  })

  it('describes a personal connection as running on your own sign-in', async () => {
    mount(PATH, ok(source({ scope: 'per_user', state: 'connected' })))
    expect(
      await screen.findByText(
        'An external system your agents can use. It runs on your own sign-in.',
      ),
    ).toBeInTheDocument()
  })

  it('says agents cannot use an expired personal connection until you sign in again', async () => {
    mount(PATH, ok(source({ scope: 'per_user', state: 'expired' })))
    expect(
      await screen.findByText(
        'An external system your agents can use. Your agents cannot use this connection until you sign in again.',
      ),
    ).toBeInTheDocument()
  })

  it('says agents cannot use a never-connected personal connection until you sign in', async () => {
    mount(PATH, ok(source({ scope: 'per_user', state: null })))
    expect(
      await screen.findByText(
        'An external system your agents can use. Your agents cannot use this connection until you sign in.',
      ),
    ).toBeInTheDocument()
  })

  it('sets document.title in the legacy "<name> — Connection — <instance>" format', async () => {
    mount(PATH, ok(source()))
    await screen.findByRole('heading', { name: 'Snowflake Warehouse' })
    await waitFor(() => expect(document.title).toBe('Snowflake Warehouse — Connection — Agnes'))
  })
})

const ONE_READ_TOOL = [
  {
    name: 'list_tables',
    description: 'List tables',
    allowed: true,
    agents_allowed: true,
    mutating: false,
  },
]

function header(): HTMLElement {
  return document.querySelector('.page-header') as HTMLElement
}

describe('ConnectionDetail — sign-in in the header', () => {
  it('has no sign-in section, status or primary action for a shared connection', async () => {
    mount(PATH, ok(source({ scope: 'shared' })))
    await screen.findByRole('heading', { name: 'Snowflake Warehouse' })
    expect(screen.queryByText('Your sign-in')).not.toBeInTheDocument()
    expect(screen.queryByText('Connected')).not.toBeInTheDocument()
    expect(screen.queryByText('Sign in needed')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Sign in' })).not.toBeInTheDocument()
  })

  it('shows Connected as the header status without a tooltip and offers manage as the secondary action', async () => {
    mount(PATH, ok(source({ scope: 'per_user', state: 'connected' })))
    await screen.findByRole('heading', { name: 'Snowflake Warehouse' })
    expect(screen.queryByText('Your sign-in')).not.toBeInTheDocument()
    expect(within(header()).getByText('Connected')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Sign in again' })).not.toBeInTheDocument()
    expect(within(header()).getByText('Connected')).not.toHaveAttribute('title')
    expect(within(header()).getByRole('link', { name: 'Manage your sign-in' })).toHaveAttribute(
      'href',
      '/settings/connections?source=src1',
    )
    expect(screen.queryByRole('menuitem', { name: 'Manage your sign-in' })).not.toBeInTheDocument()
  })

  it('shows Sign-in expired and a Sign in again primary action', async () => {
    mount(PATH, ok(source({ scope: 'per_user', state: 'expired' })))
    await screen.findByRole('heading', { name: 'Snowflake Warehouse' })
    expect(within(header()).getByText('Sign-in expired')).toBeInTheDocument()
    expect(within(header()).getByRole('link', { name: 'Sign in again' })).toHaveAttribute(
      'href',
      '/settings/connections?source=src1',
    )
  })

  it('shows Sign in needed and a Sign in primary action when never connected', async () => {
    mount(PATH, ok(source({ scope: 'per_user', state: null })))
    await screen.findByRole('heading', { name: 'Snowflake Warehouse' })
    expect(within(header()).getByText('Sign in needed')).toBeInTheDocument()
    expect(within(header()).getByRole('link', { name: 'Sign in' })).toHaveAttribute(
      'href',
      '/settings/connections?source=src1',
    )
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

  it('warns in a note, not a section footer, that blocked tools cannot be called', async () => {
    mount(PATH, ok(source()))
    const note = await screen.findByText(/Your agents cannot call a tool marked/)
    expect(note.closest('.note--warn')).not.toBeNull()
    expect(note.closest('#conn-tools')).toBeNull()
  })

  it('omits the blocked-tools note when every tool is allowed', async () => {
    mount(
      PATH,
      ok(
        source({
          tools: [
            {
              name: 'list_tables',
              description: 'List tables',
              allowed: true,
              agents_allowed: true,
              mutating: false,
            },
          ],
        }),
      ),
    )
    await screen.findByText('list_tables')
    expect(screen.queryByText(/Your agents cannot call a tool marked/)).not.toBeInTheDocument()
  })

  it('shows the empty state when the connection offers no tools', async () => {
    mount(PATH, ok(source({ tools: [] })))
    expect(
      await screen.findByText(
        'This connection offers no tools yet. An admin adds them in MCP sources.',
      ),
    ).toBeInTheDocument()
  })
})

describe('ConnectionDetail — facts band', () => {
  function band(): HTMLElement {
    return within(header()).getByLabelText('At a glance')
  }

  it('counts only allowed tools and shows the blocked count separately', async () => {
    mount(PATH, ok(source()))
    await screen.findByRole('heading', { name: 'Snowflake Warehouse' })
    expect(within(band()).getByText('Tools').nextElementSibling).toHaveTextContent('2')
    expect(within(band()).getByText('Writes not allowed').nextElementSibling).toHaveTextContent('1')
  })

  it('omits Writes not allowed when nothing is blocked', async () => {
    mount(PATH, ok(source({ tools: ONE_READ_TOOL })))
    await screen.findByRole('heading', { name: 'Snowflake Warehouse' })
    expect(within(band()).queryByText('Writes not allowed')).not.toBeInTheDocument()
  })

  it('omits the Sign-in fact for a shared connection and counts allowed writes', async () => {
    mount(PATH, ok(source({ scope: 'shared' })))
    await screen.findByRole('heading', { name: 'Snowflake Warehouse' })
    expect(within(band()).queryByText('Sign-in')).not.toBeInTheDocument()
    expect(within(band()).getByText('Can change data').nextElementSibling).toHaveTextContent('1')
  })

  it('omits the Sign-in fact for a personal connection and shows None when nothing writes', async () => {
    mount(PATH, ok(source({ scope: 'per_user', state: 'connected', tools: ONE_READ_TOOL })))
    await screen.findByRole('heading', { name: 'Snowflake Warehouse' })
    expect(within(band()).queryByText('Sign-in')).not.toBeInTheDocument()
    expect(within(band()).getByText('Can change data').nextElementSibling).toHaveTextContent('None')
  })

  it('no longer renders a Facts section in the aside', async () => {
    mount(PATH, ok(source()))
    await screen.findByRole('heading', { name: 'Snowflake Warehouse' })
    expect(screen.queryByRole('heading', { name: 'Facts' })).not.toBeInTheDocument()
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
