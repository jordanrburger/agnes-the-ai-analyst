import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const requests: Request[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  window.localStorage.setItem('agnes.artifacts-filters.layout', 'list')
  handlers.clear()
  requests.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    requests.push(req.clone())
    const url = new URL(req.url)
    const handler =
      handlers.get(`${req.method} ${url.pathname}`) ??
      (req.method === 'PATCH' && url.pathname.startsWith('/api/artifacts/')
        ? handlers.get('PATCH /api/artifacts/*')
        : undefined)
    if (!handler) return json({ detail: `unhandled ${req.method} ${req.url}` }, 500)
    return handler(req)
  })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

function artifact(id: string, title: string, status: 'final' | 'draft' | 'trashed', extra = {}) {
  return {
    id,
    title,
    status,
    head_summary: `${title} summary`,
    head_topics: ['pricing'],
    all_topics: ['pricing'],
    head_keywords: ['pricing'],
    owner_user_id: 'u-other',
    owner_name: 'Grace Hopper',
    access_label: 'everyone',
    open_comments: 0,
    my_tags: [],
    updated_at: '2026-10-03T10:00:00Z',
    url: `https://artifacts.example.com/p/${id}`,
    capabilities: { edit: false, share: false, ask_agnes: false, public_links: true },
    ...extra,
  }
}

const FACETS = {
  status: { draft: 2, final: 1, trashed: 0 },
  topics: [{ topic: 'pricing', count: 2 }],
  owners: [{ user_id: 'u-other', name: 'Grace Hopper', count: 3 }],
  agents: [{ agent_id: 'ag-1', name: 'Research agent', count: 1 }],
  made_by_my_agents: 1,
  my_labels: [{ tag: 'to-read', count: 1 }],
  total: 3,
}

const ROWS = [
  artifact('d1', 'Rough notes', 'draft', { new_for_me: true }),
  artifact('d2', 'Pricing sketch', 'draft', {
    created_by_agent_name: 'Research agent',
    data_mode: 'live',
    open_comments: 2,
  }),
  artifact('f1', 'Quarterly review', 'final', {
    owner_user_id: 'u-me',
    capabilities: { edit: true, share: true, ask_agnes: false, public_links: true },
  }),
]

function listHandler(rows = ROWS): Handler {
  return (req) => {
    const status = new URL(req.url).searchParams.get('status')
    const data = status ? rows.filter((r) => r.status === status) : rows
    return json({ data, total: data.length, limit: 25, offset: 0, view: 'all' })
  }
}

function mount(overrides: Record<string, Handler> = {}, url = '/artifacts', isAdmin = false) {
  handlers.set('GET /api/artifacts', listHandler())
  handlers.set('GET /api/artifacts/facets', () => json(FACETS))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: 'u-me', email: 'ada@example.com', name: 'Ada', is_admin: isAdmin },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/artifacts',
    routes: [{ path: '/artifacts', spa: true }],
  }
  const history = createMemoryHistory({ initialEntries: [url] })
  const router = createAppRouter(bootstrap, api, history)
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return { history }
}

function listRequests() {
  return requests
    .filter((r) => r.method === 'GET' && new URL(r.url).pathname === '/api/artifacts')
    .map((r) => new URL(r.url).searchParams)
    .filter((params) => params.get('keyword') !== 'artifacts-guide')
}

function rowOf(title: string) {
  return screen.getByText(title).closest('tr') as HTMLElement
}

describe('ArtifactsFiltersPage', () => {
  async function openShare(user: ReturnType<typeof userEvent.setup>, drawer: HTMLElement) {
    await user.click(await within(drawer).findByRole('button', { name: 'Share' }))
    return screen.findByRole('dialog', { name: /^Share “/ })
  }

  it('draws a long list in batches and the rest on Load more', async () => {
    const many = Array.from({ length: 60 }, (_, i) =>
      artifact(`m${i}`, `Note ${String(i).padStart(2, '0')}`, 'draft'),
    )
    mount({ 'GET /api/artifacts': listHandler(many) })
    await screen.findByText('Note 00')
    expect(screen.queryByText('Note 59')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
    expect(await screen.findByText('Note 59')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument()
  }, 20_000)

  it('opens on All I can see as one list, sorted by last edited, with a status on every row', async () => {
    mount()
    await screen.findByText('Rough notes')
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('All I can see')
    const query = listRequests().find((p) => p.get('view') === 'all' && p.get('limit') === '200')
    expect(query?.get('sort')).toBe('updated')
    expect(query?.get('status')).toBeNull()
    expect(within(rowOf('Quarterly review')).getByText('Final')).toBeInTheDocument()
    expect(within(rowOf('Rough notes')).getByText('Draft')).toBeInTheDocument()
    expect(screen.getAllByRole('columnheader')).toHaveLength(7)
  })

  it('shows flags only when they apply and the agent in Made by', async () => {
    mount()
    await screen.findByText('Pricing sketch')
    expect(within(rowOf('Rough notes')).getByText('New')).toBeInTheDocument()
    const sketch = rowOf('Pricing sketch')
    expect(within(sketch).getByRole('img', { name: 'Live data' })).toBeInTheDocument()
    expect(within(sketch).getByRole('img', { name: '2 open comments' })).toBeInTheDocument()
    expect(within(sketch).getByText('Research agent')).toBeInTheDocument()
    expect(within(sketch).getByText('Grace Hopper’s agent')).toBeInTheDocument()
    expect(screen.queryByText('#pricing')).not.toBeInTheDocument()
  })

  it('Status is one of the filters and lands in the URL', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    await user.keyboard('f')
    const menu = await screen.findByRole('menu', { name: 'Filter artifacts' })
    await user.click(within(menu).getByRole('button', { name: /^Status/ }))
    await user.click(within(menu).getByRole('checkbox', { name: /^Final/ }))
    await waitFor(() => expect(history.location.search).toContain('state=Final'))
    await waitFor(() => expect(screen.queryByText('Rough notes')).not.toBeInTheDocument())
    expect(screen.getByText('Quarterly review')).toBeInTheDocument()
  })

  it('Display sets the order, marks a changed one, and Reset puts it back', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    expect(screen.queryByRole('button', { name: /^Sort by/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /^Display/ }))
    expect(screen.getByRole('combobox', { name: 'Ordering' })).toHaveTextContent('Last edited')
    await user.click(screen.getByRole('combobox', { name: 'Ordering' }))
    await user.click(await screen.findByRole('option', { name: 'Title' }))
    await waitFor(() => expect(history.location.search).toContain('sort=title'))
    expect(screen.getByRole('combobox', { name: 'Ordering' })).toHaveTextContent('Title')
    expect(screen.getByText('Sorted by title')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Reset to default' }))
    await waitFor(() => expect(history.location.search).not.toContain('sort='))
  })

  it('F opens the Library-style Filter menu; several values apply at once and become editable chips', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    await user.keyboard('f')
    const menu = await screen.findByRole('menu', { name: 'Filter artifacts' })
    await user.click(within(menu).getByRole('button', { name: /^Owner/ }))
    await user.click(within(menu).getByRole('checkbox', { name: /^You/ }))
    await user.click(within(menu).getByRole('checkbox', { name: /^Grace Hopper/ }))
    await user.click(within(menu).getByRole('button', { name: /^Agent/ }))
    await user.click(within(menu).getByRole('checkbox', { name: /^Research agent/ }))
    await user.click(within(menu).getByRole('button', { name: 'Done' }))
    await waitFor(() => expect(history.location.search).toContain('owner=You%2CGrace+Hopper'))
    expect(history.location.search).toContain('agent=Research+agent')
    expect(screen.getByText('Pricing sketch')).toBeInTheDocument()
    expect(screen.queryByText('Rough notes')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Edit filter — Owner: You, Grace Hopper' }))
    expect(await screen.findByRole('checkbox', { name: /^You/ })).toBeChecked()
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: 'Clear Agent filter' }))
    await waitFor(() => expect(history.location.search).not.toContain('agent='))
    expect(await screen.findByText('Rough notes')).toBeInTheDocument()
  }, 20_000)

  it('restores the view and filters from the URL, including old live=1 and status links', async () => {
    const { history } = mount({}, '/artifacts?view=mine&agent=Research%20agent&live=1')
    await screen.findByText('Pricing sketch')
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('My work')
    expect(screen.getByRole('link', { name: 'My work' })).toHaveAttribute('aria-current', 'page')
    expect(screen.queryByText('Rough notes')).not.toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Edit filter — Agent: Research agent' }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Edit filter — Data: Live data' }),
    ).toBeInTheDocument()
    expect(listRequests().at(-1)?.get('view')).toBe('mine')
    await waitFor(() => expect(history.location.search).not.toContain('live='))
  })

  it('when nothing matches it names the filter to remove and how many that would show', async () => {
    const user = userEvent.setup()
    const { history } = mount({}, '/artifacts?topic=pricing&owner=Nobody')
    expect(
      await screen.findByText(/Removing “Owner: Nobody” would show 3 artifacts\./),
    ).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Remove “Owner: Nobody”' }))
    await waitFor(() => expect(history.location.search).not.toContain('owner='))
    expect(history.location.search).toContain('topic=pricing')
  })

  it('a new user can start an artifact from an empty page with no empty toolbar', async () => {
    const user = userEvent.setup()
    mount({ 'GET /api/artifacts': listHandler([]) })
    await screen.findAllByRole('button', { name: /^Try it/ })
    await user.click(screen.getByRole('button', { name: 'New artifact' }))
    expect(await screen.findByRole('dialog', { name: /New artifact/ })).toBeInTheDocument()
    expect(screen.queryByRole('searchbox', { name: 'Search artifacts' })).not.toBeInTheDocument()
  }, 20_000)

  it('puts one New menu in the page header, with New artifact and New report', async () => {
    const user = userEvent.setup()
    mount()
    const search = await screen.findByRole('searchbox', { name: 'Search artifacts' })
    const button = screen.getByRole('button', { name: 'New' })
    const title = screen.getByRole('heading', { level: 1 })
    expect(title.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(button.compareDocumentPosition(search) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'New report' })).not.toBeInTheDocument()
    await user.click(button)
    expect(await screen.findByRole('menuitem', { name: 'New report' })).toBeInTheDocument()
    await user.click(screen.getByRole('menuitem', { name: 'New artifact' }))
    expect(await screen.findByRole('dialog', { name: /New artifact/ })).toBeInTheDocument()
  })

  it('Sent to me keeps what was sent to you or your groups', async () => {
    const shared = [
      artifact('s1', 'Team plan', 'draft', {
        access_label: 'selected',
        via_group_ids: ['g-team'],
      }),
      artifact('s2', 'Company handbook', 'final', {
        access_label: 'everyone',
        via_group_ids: ['everyone'],
      }),
      artifact('s3', 'Pricing for you', 'final', {
        access_label: 'everyone',
        shared_directly: true,
      }),
      artifact('s4', 'Finance only', 'final', {
        access_label: 'selected',
        via_group_ids: ['everyone'],
      }),
    ]
    mount({ 'GET /api/artifacts': listHandler(shared) }, '/artifacts?view=shared')
    await screen.findByText('Team plan')
    expect(screen.getByText('Pricing for you')).toBeInTheDocument()
    expect(screen.queryByText('Company handbook')).not.toBeInTheDocument()
    expect(screen.queryByText('Finance only')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Sent to me')
    expect(listRequests().some((p) => p.get('view') === 'shared' && p.get('limit') === '200')).toBe(
      true,
    )
  })

  it('the sidebar moves between places', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    await user.click(screen.getAllByRole('link', { name: /^Watching/ })[0] as HTMLElement)
    await waitFor(() => expect(history.location.search).toContain('watching=true'))
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Watching')
  })

  it('Back returns to the previous place', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    await user.click(screen.getAllByRole('link', { name: /^Watching/ })[0] as HTMLElement)
    await waitFor(() => expect(history.location.search).toContain('watching=true'))
    history.back()
    await waitFor(() => expect(history.location.search).toBe(''))
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('All I can see')
  })

  it('Design systems open inside the page, and a new one is created from a side panel', async () => {
    const user = userEvent.setup()
    const created: unknown[] = []
    const { history } = mount({
      'GET /api/design-systems': () =>
        json({
          data: [
            {
              id: 'ds_1',
              slug: 'exec-report',
              name: 'Executive Report',
              description: 'Navy and gold',
              owner_email: 'ada@example.com',
              guide_url: 'https://artifacts.example.com/ds/exec-report',
              head_version: 2,
              swatches: {
                background: '#ffffff',
                accent: '#14284b',
                font_heading: '"Source Serif 4", Georgia, serif',
                font_body: 'Inter, sans-serif',
                chart_palette: ['#14284b', '#b8862b'],
              },
            },
          ],
          reader_host_configured: true,
        }),
      'POST /api/design-systems': async (req) => {
        created.push(await req.json())
        return json({ id: 'ds_2', slug: 'board-pack', name: 'Board pack' }, 201)
      },
    })
    await screen.findByText('Rough notes')
    await user.click(screen.getAllByRole('link', { name: /^Design systems/ })[0] as HTMLElement)
    await waitFor(() => expect(history.location.search).toContain('view=design-systems'))
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Design systems')
    await user.click(await screen.findByRole('link', { name: 'Executive Report' }))
    await waitFor(() => expect(history.location.search).toContain('sel=exec-report'))
    const details = await screen.findByRole('complementary', { name: 'Design system' })
    expect(within(details).getByText(/Agnes design system exec-report/)).toBeInTheDocument()
    expect(within(details).getByText('Source Serif 4')).toBeInTheDocument()
    for (const link of within(details).getAllByRole('link', { name: /Open style guide/ }))
      expect(link).toHaveAttribute('href', 'https://artifacts.example.com/ds/exec-report')
    await user.click(within(details).getByRole('button', { name: 'Close details' }))
    await waitFor(() => expect(history.location.search).not.toContain('sel='))
    await user.click(screen.getByRole('button', { name: 'New design system' }))
    expect(await screen.findByText(/agnes design-system create/)).toBeInTheDocument()
    await user.type(await screen.findByLabelText('Name'), 'Board pack')
    expect(screen.getByLabelText('Short name for links')).toHaveValue('board-pack')
    await user.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() =>
      expect(created).toEqual([{ slug: 'board-pack', name: 'Board pack', description: null }]),
    )
  })

  it("Show details opens an artifact's details beside the list, where you can rename and tag it", async () => {
    const user = userEvent.setup()
    const patches: unknown[] = []
    const tagCalls: unknown[] = []
    let myTags: string[] = []
    const { history } = mount({
      'GET /api/artifacts': (req) =>
        listHandler([
          artifact('d9', 'Board pack', 'draft', {
            my_tags: myTags,
            capabilities: { edit: true, share: true, ask_agnes: false, public_links: true },
          }),
        ])(req),
      'GET /api/artifacts/d9/versions': () =>
        json({ data: [{ number: 2, note: 'Added Q3' }], head_version: 2, may_publish: true }),
      'PATCH /api/artifacts/*': async (req) => {
        patches.push(await req.json())
        return json({})
      },
      'PUT /api/artifacts/d9/tags': async (req) => {
        tagCalls.push(await req.json())
        myTags = ['board']
        return json({ tags: ['board'] })
      },
    })
    await screen.findByText('Board pack')
    await user.click(screen.getByRole('button', { name: 'Actions for Board pack' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Show details' }))
    await waitFor(() => expect(history.location.search).toContain('sel=d9'))
    const drawer = await screen.findByRole('complementary', { name: 'Artifact details' })
    expect(within(drawer).getByRole('heading', { level: 2 })).toHaveTextContent('Board pack')
    await user.click(within(drawer).getByRole('button', { name: 'Rename' }))
    const titleInput = within(drawer).getByRole('textbox', { name: 'Title' })
    await user.clear(titleInput)
    await user.type(titleInput, 'Board pack October{Enter}')
    await waitFor(() => expect(patches).toContainEqual({ title: 'Board pack October' }))
    await user.click(within(drawer).getByRole('button', { name: 'Add tag' }))
    await user.type(await screen.findByPlaceholderText('Find or create a tag'), 'Board')
    await user.click(await screen.findByRole('option', { name: /Create tag “board”/ }))
    await waitFor(() => expect(tagCalls).toEqual([{ add: ['board'], remove: [] }]))
    expect(within(drawer).getByRole('button', { name: 'Remove tag board' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(tagCalls).toHaveLength(1)
    expect(await within(drawer).findByText('Added Q3')).toBeInTheDocument()
    ;(document.activeElement as HTMLElement | null)?.blur()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(history.location.search).not.toContain('sel='))
  }, 20_000)

  it('shares from the Share dialog: adds a person, changes a group role and removes an admin-added group', async () => {
    const user = userEvent.setup()
    const puts: unknown[] = []
    let state = {
      resource_type: 'artifact',
      resource_id: 's1',
      visibility: 'shared',
      group_ids: ['g-fin', 'g-foreign'],
      levels: {},
      users: [{ user_id: 'u-bo', email: 'bo@example.com', name: 'Bo Li', level: 'read' }],
    }
    mount(
      {
        'GET /api/artifacts': listHandler([
          artifact('s1', 'Pricing deck', 'draft', {
            owner_user_id: 'u-me',
            access_label: 'selected',
            visibility: 'instance',
            instance_audience: 'shared',
            capabilities: { edit: true, share: true, ask_agnes: false, public_links: true },
          }),
        ]),
        'GET /api/artifacts/s1/versions': () => json({ data: [], head_version: 1 }),
        'GET /api/sharing/artifact/s1': () => json(state),
        'PUT /api/sharing/artifact/s1': async (req) => {
          const body = (await req.json()) as Record<string, unknown>
          puts.push(body)
          if (body.users)
            state = {
              ...state,
              users: [
                ...state.users,
                { user_id: 'u-cy', email: 'cy@example.com', name: 'Cy Park', level: 'read' },
              ],
            }
          if (body.levels) state = { ...state, levels: body.levels as Record<string, string> }
          if (body.remove_group_ids) state = { ...state, group_ids: ['g-fin'] }
          return json(state)
        },
        'GET /api/sharing/groups': () =>
          json([
            { id: 'everyone', name: 'Everyone', is_everyone: true },
            { id: 'g-fin', name: 'Finance', is_everyone: false },
          ]),
        'GET /api/artifacts/people': () =>
          json({ data: [{ user_id: 'u-cy', email: 'cy@example.com', name: 'Cy Park' }] }),
      },
      '/artifacts?sel=s1',
    )
    const drawer = await screen.findByRole('complementary', { name: 'Artifact details' })
    const share = await openShare(user, drawer)
    expect(await within(share).findByText('Bo Li')).toBeInTheDocument()
    expect(within(share).getByText('Finance')).toBeInTheDocument()
    expect(within(share).getByText('A group you are not in')).toBeInTheDocument()
    const add = within(share).getByPlaceholderText('Search people or groups to add')
    add.focus()
    await user.keyboard('cy')
    expect(screen.queryByRole('option', { name: 'Everyone' })).not.toBeInTheDocument()
    await user.click(await screen.findByRole('option', { name: /Cy Park/ }))
    await waitFor(() =>
      expect(puts[0]).toEqual({
        users: [
          { email: 'bo@example.com', level: 'read' },
          { email: 'cy@example.com', level: 'read' },
        ],
      }),
    )
    await user.click(within(share).getByRole('combobox', { name: 'Role for Finance' }))
    await user.click(await screen.findByRole('option', { name: /Editor/ }))
    await waitFor(() =>
      expect(puts[1]).toEqual({ group_ids: ['g-fin'], levels: { 'g-fin': 'manage' } }),
    )
    await user.click(within(share).getByRole('button', { name: 'Remove A group you are not in' }))
    const confirm = await screen.findByRole('dialog', { name: 'Remove this group?' })
    expect(puts).toHaveLength(2)
    await user.click(within(confirm).getByRole('button', { name: 'Remove group' }))
    await waitFor(() => expect(puts[2]).toEqual({ remove_group_ids: ['g-foreign'] }))
  }, 20_000)

  it('asks before making an artifact public, then lets the owner add a password', async () => {
    const user = userEvent.setup()
    const calls: string[] = []
    let row: ReturnType<typeof artifact> & Record<string, unknown> = artifact(
      'p1',
      'Launch plan',
      'draft',
      {
        owner_user_id: 'u-me',
        visibility: 'instance',
        instance_audience: 'shared',
        capabilities: { edit: true, share: true, ask_agnes: false, public_links: true },
      },
    )
    mount(
      {
        'GET /api/artifacts': (req) => listHandler([row])(req),
        'GET /api/artifacts/p1/versions': () => json({ data: [], head_version: 1 }),
        'GET /api/sharing/artifact/p1': () =>
          json({
            resource_type: 'artifact',
            resource_id: 'p1',
            visibility: 'private',
            group_ids: [],
            levels: {},
            users: [],
          }),
        'GET /api/sharing/groups': () => json([]),
        'PUT /api/artifacts/p1/visibility': async (req) => {
          calls.push(`visibility ${JSON.stringify(await req.json())}`)
          row = { ...row, visibility: 'public' }
          return json({})
        },
        'PUT /api/artifacts/p1/password': async (req) => {
          calls.push(`password ${JSON.stringify(await req.json())}`)
          row = { ...row, has_password: true }
          return json({})
        },
      },
      '/artifacts?sel=p1',
    )
    const drawer = await screen.findByRole('complementary', { name: 'Artifact details' })
    const share = await openShare(user, drawer)
    await user.click(await within(share).findByRole('combobox', { name: 'Who can open it' }))
    await user.click(await screen.findByRole('option', { name: 'Anyone with the link' }))
    const dialog = await screen.findByRole('dialog', { name: 'Make it public?' })
    expect(calls).toEqual([])
    await user.click(within(dialog).getByRole('button', { name: 'Make public' }))
    await waitFor(() => expect(calls).toEqual(['visibility {"visibility":"public"}']))
    await user.click(await within(share).findByRole('button', { name: 'Add password' }))
    await user.type(within(share).getByLabelText('New password'), 'hunter22{Enter}')
    await waitFor(() => expect(calls[1]).toBe('password {"password":"hunter22"}'))
    expect(await within(share).findByText('Asks for a password')).toBeInTheDocument()
  }, 20_000)

  it('undoing a change away from public asks again before making it public', async () => {
    const user = userEvent.setup()
    const calls: string[] = []
    let row: ReturnType<typeof artifact> & Record<string, unknown> = artifact(
      'p2',
      'Open plan',
      'draft',
      {
        owner_user_id: 'u-me',
        visibility: 'public',
        access_label: 'public',
        capabilities: { edit: true, share: true, ask_agnes: false, public_links: true },
      },
    )
    mount(
      {
        'GET /api/artifacts': (req) => listHandler([row])(req),
        'GET /api/artifacts/p2/versions': () => json({ data: [], head_version: 1 }),
        'GET /api/sharing/artifact/p2': () =>
          json({
            resource_type: 'artifact',
            resource_id: 'p2',
            visibility: 'public',
            group_ids: [],
            levels: {},
            users: [],
          }),
        'GET /api/sharing/groups': () => json([]),
        'PUT /api/artifacts/p2/visibility': async (req) => {
          const body = (await req.json()) as { visibility: string }
          calls.push(body.visibility)
          row = { ...row, visibility: body.visibility }
          return json({})
        },
        'PATCH /api/artifacts/*': () => json({}),
      },
      '/artifacts?sel=p2',
    )
    const drawer = await screen.findByRole('complementary', { name: 'Artifact details' })
    const share = await openShare(user, drawer)
    await user.click(await within(share).findByRole('combobox', { name: 'Who can open it' }))
    await user.click(
      await screen.findByRole('option', { name: 'Only the people and groups below' }),
    )
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]).not.toBe('public')
    await screen.findAllByText('Only the people and groups below can open it now')
    const status = within(share).getByRole('status')
    expect(status).toHaveTextContent('Only the people and groups below can open it now')
    await user.click(within(status).getByRole('button', { name: 'Undo' }))
    expect(await screen.findByRole('dialog', { name: 'Make it public?' })).toBeInTheDocument()
    expect(screen.getByRole('dialog', { name: /^Share “/ })).toBeInTheDocument()
    expect(calls).toHaveLength(1)
  }, 20_000)

  it('saves one status change at a time and ignores clicks while it saves', async () => {
    const user = userEvent.setup()
    const patches: unknown[] = []
    let release: () => void = () => undefined
    mount(
      {
        'GET /api/artifacts': listHandler([
          artifact('s1', 'Status test', 'final', {
            capabilities: { edit: true, share: false, ask_agnes: false, public_links: true },
          }),
        ]),
        'GET /api/artifacts/s1/versions': () => json({ data: [], head_version: 1 }),
        'GET /api/sharing/groups': () => json([]),
        'PATCH /api/artifacts/*': async (req) => {
          patches.push(await req.json())
          await new Promise<void>((resolve) => {
            release = resolve
          })
          return json({})
        },
      },
      '/artifacts?sel=s1',
    )
    const drawer = await screen.findByRole('complementary', { name: 'Artifact details' })
    await user.click(await within(drawer).findByRole('button', { name: 'Status: Final' }))
    await user.click(await screen.findByRole('menuitemradio', { name: 'Draft' }))
    await waitFor(() => expect(patches).toHaveLength(1))
    expect(within(drawer).getByRole('button', { name: 'Status: Draft' })).toBeInTheDocument()
    await user.click(within(drawer).getByRole('button', { name: 'Status: Draft' }))
    await user.click(await screen.findByRole('menuitemradio', { name: 'Final' }))
    await user.click(within(drawer).getByRole('button', { name: /^Status:/ }))
    await user.click(await screen.findByRole('menuitemradio', { name: 'Draft' }))
    release()
    await waitFor(() => expect(patches).toEqual([{ status: 'draft' }]))
  })

  it('tells someone who cannot share how they got access and who can change it', async () => {
    mount(
      {
        'GET /api/artifacts': listHandler([
          artifact('r9', 'Team roadmap', 'final', {
            access_label: 'selected',
            instance_audience: 'shared',
            via_group_ids: ['g-eng'],
          }),
        ]),
        'GET /api/artifacts/r9/versions': () => json({ data: [], head_version: 1 }),
        'GET /api/sharing/groups': () =>
          json([{ id: 'g-eng', name: 'Engineering', is_everyone: false }]),
      },
      '/artifacts?sel=r9',
    )
    const drawer = await screen.findByRole('complementary', { name: 'Artifact details' })
    expect(await within(drawer).findByText('Selected people')).toBeInTheDocument()
    expect(within(drawer).queryByRole('button', { name: 'Share' })).not.toBeInTheDocument()
    expect(
      await within(drawer).findByText(/You can open it as a member of Engineering\./),
    ).toHaveTextContent(/Only the owner, Grace Hopper, can change who has access/)
    expect(screen.queryByPlaceholderText('Search people or groups to add')).not.toBeInTheDocument()
    expect(requests.some((r) => new URL(r.url).pathname.startsWith('/api/sharing/artifact'))).toBe(
      false,
    )
  })

  it('opens the Share dialog from the row menu, every time', async () => {
    const user = userEvent.setup()
    mount({
      'GET /api/artifacts/f1/versions': () => json({ data: [], head_version: 1 }),
      'GET /api/sharing/artifact/f1': () =>
        json({
          resource_type: 'artifact',
          resource_id: 'f1',
          visibility: 'workspace',
          group_ids: ['everyone'],
          levels: {},
          users: [],
        }),
      'GET /api/sharing/groups': () =>
        json([{ id: 'everyone', name: 'Everyone', is_everyone: true }]),
    })
    await screen.findByText('Quarterly review')
    await user.click(screen.getByRole('button', { name: 'Actions for Quarterly review' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Share…' }))
    let share = await screen.findByRole('dialog', { name: /^Share “/ })
    await waitFor(() =>
      expect(document.activeElement).toBe(
        within(share).getByPlaceholderText('Search people or groups to add'),
      ),
    )
    expect(await within(share).findByText('Everyone who signs in here')).toBeInTheDocument()
    await user.click(within(share).getByRole('button', { name: 'Done' }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: /^Share “/ })).toBeNull())
    await user.click(screen.getByRole('button', { name: 'Actions for Quarterly review' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Share…' }))
    share = await screen.findByRole('dialog', { name: /^Share “/ })
    await waitFor(() =>
      expect(document.activeElement).toBe(
        within(share).getByPlaceholderText('Search people or groups to add'),
      ),
    )
  }, 20_000)

  it('locks the sharing controls while a change is saving', async () => {
    const user = userEvent.setup()
    let release: () => void = () => {}
    const state = {
      resource_type: 'artifact',
      resource_id: 'k1',
      visibility: 'shared',
      group_ids: ['g-fin'],
      levels: {},
      users: [],
    }
    mount(
      {
        'GET /api/artifacts': listHandler([
          artifact('k1', 'Ops review', 'draft', {
            owner_user_id: 'u-me',
            capabilities: { edit: true, share: true, ask_agnes: false, public_links: true },
          }),
        ]),
        'GET /api/artifacts/k1/versions': () => json({ data: [], head_version: 1 }),
        'GET /api/sharing/artifact/k1': () => json(state),
        'PUT /api/sharing/artifact/k1': () =>
          new Promise<Response>((resolve) => {
            release = () => resolve(json({ ...state, group_ids: [] }))
          }),
        'GET /api/sharing/groups': () =>
          json([{ id: 'g-fin', name: 'Finance', is_everyone: false }]),
      },
      '/artifacts?sel=k1',
    )
    const drawer = await screen.findByRole('complementary', { name: 'Artifact details' })
    const share = await openShare(user, drawer)
    await user.click(await within(share).findByRole('button', { name: 'Remove Finance' }))
    await waitFor(() =>
      expect(within(share).getByPlaceholderText('Search people or groups to add')).toBeDisabled(),
    )
    expect(within(share).getByRole('button', { name: 'Remove Finance' })).toBeDisabled()
    release()
    await waitFor(() => expect(within(share).queryByText('Finance')).not.toBeInTheDocument())
    expect(within(share).getByPlaceholderText('Search people or groups to add')).toBeEnabled()
  })

  it('puts the cursor in the tag field when Edit tags is chosen, every time', async () => {
    const user = userEvent.setup()
    mount({ 'GET /api/artifacts/f1/versions': () => json({ data: [], head_version: 1 }) })
    await screen.findByText('Quarterly review')
    for (let i = 0; i < 2; i++) {
      await user.click(screen.getByRole('button', { name: 'Actions for Quarterly review' }))
      await user.click(await screen.findByRole('menuitem', { name: 'Edit tags…' }))
      await screen.findByRole('complementary', { name: 'Artifact details' })
      await waitFor(() =>
        expect(document.activeElement).toBe(screen.getByPlaceholderText('Find or create a tag')),
      )
      await user.keyboard('{Escape}')
      await waitFor(() => expect(screen.queryByPlaceholderText('Find or create a tag')).toBeNull())
    }
  })

  it('keeps comment rules in Share and points reader settings to the settings page', async () => {
    const user = userEvent.setup()
    const patches: unknown[] = []
    mount(
      {
        'GET /api/artifacts/f1/versions': () => json({ data: [], head_version: 1 }),
        'GET /api/sharing/artifact/f1': () =>
          json({
            resource_type: 'artifact',
            resource_id: 'f1',
            visibility: 'private',
            group_ids: [],
            levels: {},
            users: [],
          }),
        'GET /api/sharing/groups': () => json([]),
        'PATCH /api/artifacts/*': async (req) => {
          patches.push(await req.json())
          return json({})
        },
      },
      '/artifacts?sel=f1',
    )
    const drawer = await screen.findByRole('complementary', { name: 'Artifact details' })
    const settingsLink = await within(drawer).findByText('settings page')
    expect(within(drawer).queryByLabelText(/Count readers/)).not.toBeInTheDocument()
    expect(settingsLink.closest('a')).toHaveAttribute('href', expect.stringContaining('f1'))
    const share = await openShare(user, drawer)
    expect(within(share).getByRole('combobox', { name: 'Who can comment' })).toBeEnabled()
    expect(
      within(share).queryByText(/Comments are closed while it is final/),
    ).not.toBeInTheDocument()
    await user.click(within(share).getByRole('button', { name: 'Done' }))
    await user.click(within(drawer).getByRole('button', { name: 'Status: Final' }))
    await user.click(await screen.findByRole('menuitemradio', { name: 'Draft' }))
    await waitFor(() => expect(patches[0]).toEqual({ status: 'draft' }))
  })

  it('changes who can comment on a draft', async () => {
    const user = userEvent.setup()
    const patches: unknown[] = []
    mount(
      {
        'GET /api/artifacts': listHandler([
          artifact('d9', 'Working notes', 'draft', {
            capabilities: { edit: true, share: true, ask_agnes: false, public_links: true },
          }),
        ]),
        'GET /api/artifacts/d9/versions': () => json({ data: [], head_version: 1 }),
        'GET /api/sharing/groups': () => json([]),
        'GET /api/sharing/artifact/d9': () =>
          json({
            resource_type: 'artifact',
            resource_id: 'd9',
            visibility: 'private',
            group_ids: [],
            levels: {},
            users: [],
          }),
        'PATCH /api/artifacts/*': async (req) => {
          patches.push(await req.json())
          return json({})
        },
      },
      '/artifacts?sel=d9',
    )
    const drawer = await screen.findByRole('complementary', { name: 'Artifact details' })
    const share = await openShare(user, drawer)
    await user.click(await within(share).findByRole('combobox', { name: 'Who can comment' }))
    await user.click(await screen.findByRole('option', { name: 'Only Commenters and Editors' }))
    await waitFor(() => expect(patches[0]).toEqual({ comments_open: false }))
  })

  it('sends an editor who cannot share to the settings page for comment rules', async () => {
    mount(
      {
        'GET /api/artifacts': listHandler([
          artifact('e1', 'Team notes', 'draft', {
            capabilities: { edit: true, share: false, ask_agnes: false, public_links: true },
          }),
        ]),
        'GET /api/artifacts/e1/versions': () => json({ data: [], head_version: 1 }),
        'GET /api/sharing/groups': () => json([]),
      },
      '/artifacts?sel=e1',
    )
    const drawer = await screen.findByRole('complementary', { name: 'Artifact details' })
    const link = await within(drawer).findByText('settings page')
    expect(within(drawer).queryByRole('button', { name: 'Share' })).not.toBeInTheDocument()
    expect(link.closest('p')).toHaveTextContent(/^Comment rules, reader counts and Ask Agnes/)
    expect(link.closest('a')).toHaveAttribute('href', expect.stringContaining('e1'))
  })

  it('shows the open comments in the details, with the quoted passage', async () => {
    mount(
      {
        'GET /api/artifacts': listHandler([
          artifact('c1', 'Pipeline review', 'draft', {
            open_comments: 1,
            review_url: 'https://artifacts.example.com/p/c1#review',
          }),
        ]),
        'GET /api/artifacts/c1/versions': () => json({ data: [], head_version: 1 }),
        'GET /api/sharing/groups': () => json([]),
        'GET /api/artifacts/c1/comments': () =>
          json({
            data: [
              {
                id: 't1',
                author_name: 'Jonas Weber',
                body: 'Can we drop this to 20%?',
                selector: { exact: 'Qualified 40%' },
                created_at: '2026-10-03T09:00:00Z',
                url: 'https://artifacts.example.com/p/c1#t1',
              },
            ],
            counts: { open: 1 },
            may_comment: true,
            may_moderate: false,
            scope: 'all',
          }),
      },
      '/artifacts?sel=c1',
    )
    const drawer = await screen.findByRole('complementary', { name: 'Artifact details' })
    expect(await within(drawer).findByText('Can we drop this to 20%?')).toBeInTheDocument()
    expect(within(drawer).getByText('Jonas Weber')).toBeInTheDocument()
    expect(within(drawer).getByText('Qualified 40%')).toBeInTheDocument()
    expect(within(drawer).getByRole('link', { name: 'Reply' })).toHaveAttribute(
      'href',
      'https://artifacts.example.com/p/c1#t1',
    )
  })

  it('keeps the tag of the place you are in visible on each row', async () => {
    mount(
      {
        'GET /api/artifacts': listHandler([
          artifact('g1', 'Board pack', 'draft', { my_tags: ['alpha', 'beta', 'board'] }),
        ]),
      },
      '/artifacts?tag=board',
    )
    await screen.findByText('Board pack')
    expect(within(rowOf('Board pack')).getByText('board')).toBeInTheDocument()
  })

  it('watches straight from the row with the eye button', async () => {
    const user = userEvent.setup()
    const watched: string[] = []
    mount({
      'POST /api/artifacts/f1/watches': (req) => {
        watched.push(new URL(req.url).pathname)
        return json({ id: 'w1', artifact_id: 'f1', events: ['version', 'comment'] }, 201)
      },
    })
    await screen.findByText('Quarterly review')
    const eye = screen.getByRole('button', { name: 'Watch Quarterly review' })
    expect(eye).toHaveAttribute('aria-pressed', 'false')
    await user.click(eye)
    await waitFor(() => expect(watched).toEqual(['/api/artifacts/f1/watches']))
  })

  it('opens channel setup when a bulk watch finds no default channel', async () => {
    const user = userEvent.setup()
    mount({
      'GET /api/artifacts': listHandler([
        artifact('w1', 'First to watch', 'draft'),
        artifact('w2', 'Second to watch', 'draft'),
      ]),
      'POST /api/artifacts/w1/watches': () =>
        json({ detail: { error: 'no_default_channel', message: 'No default channel' } }, 409),
      'POST /api/artifacts/w2/watches': () =>
        json({ detail: { error: 'no_default_channel', message: 'No default channel' } }, 409),
    })
    await screen.findByText('First to watch')
    await user.click(screen.getByRole('checkbox', { name: 'Select all shown' }))
    const bar = screen.getByRole('region', { name: 'Selected artifacts' })
    await user.click(within(bar).getByRole('button', { name: 'Watch' }))
    expect(await screen.findByRole('dialog', { name: /Watch this artifact/ })).toBeInTheDocument()
  }, 20_000)

  it('selects several artifacts and marks the ones you can edit as final in one go', async () => {
    const user = userEvent.setup()
    const patched: string[] = []
    mount({
      'GET /api/artifacts': listHandler([
        artifact('e1', 'Mine one', 'draft', {
          capabilities: { edit: true, share: true, ask_agnes: false, public_links: true },
        }),
        artifact('e2', 'Mine two', 'draft', {
          capabilities: { edit: true, share: true, ask_agnes: false, public_links: true },
        }),
        artifact('r1', 'Read only', 'draft'),
      ]),
      'PATCH /api/artifacts/*': (req) => {
        patched.push(new URL(req.url).pathname)
        return json({})
      },
    })
    await screen.findByText('Mine one')
    await user.click(screen.getByRole('checkbox', { name: 'Select all shown' }))
    const bar = screen.getByRole('region', { name: 'Selected artifacts' })
    expect(bar).toHaveTextContent('3 selected')
    await user.click(within(bar).getByRole('button', { name: 'Mark as final' }))
    await waitFor(() => expect(patched.sort()).toEqual(['/api/artifacts/e1', '/api/artifacts/e2']))
    expect(await screen.findByText(/1 artifact left as it was/)).toBeInTheDocument()
  })

  it('Enter on a partly typed tag applies the existing tag rather than creating a new one', async () => {
    const user = userEvent.setup()
    const tagCalls: unknown[] = []
    mount({
      'GET /api/artifacts': listHandler([artifact('t2', 'Plain one', 'draft')]),
      'GET /api/artifacts/t2/versions': () => json({ data: [], head_version: 1 }),
      'PUT /api/artifacts/t2/tags': async (req) => {
        tagCalls.push(await req.json())
        return json({ tags: ['to-read'] })
      },
    })
    await screen.findByText('Plain one')
    await user.click(screen.getByRole('button', { name: 'Actions for Plain one' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Edit tags…' }))
    const input = await screen.findByPlaceholderText('Find or create a tag')
    await waitFor(() => expect(document.activeElement).toBe(input))
    await user.keyboard('to-r{Enter}')
    await waitFor(() => expect(tagCalls).toEqual([{ add: ['to-read'], remove: [] }]))
  })

  it('typing in the tag list never offers to take off a tag that is already on it', async () => {
    const user = userEvent.setup()
    const tagCalls: unknown[] = []
    mount({
      'GET /api/artifacts': listHandler([
        artifact('t3', 'Tagged one', 'draft', { my_tags: ['to-read'] }),
      ]),
      'GET /api/artifacts/t3/versions': () => json({ data: [], head_version: 1 }),
      'PUT /api/artifacts/t3/tags': async (req) => {
        tagCalls.push(await req.json())
        return json({ tags: [] })
      },
    })
    await screen.findByText('Tagged one')
    await user.click(screen.getByRole('button', { name: 'Actions for Tagged one' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Edit tags…' }))
    const input = await screen.findByPlaceholderText('Find or create a tag')
    await waitFor(() => expect(document.activeElement).toBe(input))
    await user.keyboard('to-r')
    expect(await screen.findByText('Already on it: to-read')).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: /^to-read/ })).not.toBeInTheDocument()
    await user.keyboard('ead')
    expect(await screen.findByText('Every matching tag is already on it.')).toBeInTheDocument()
    await user.keyboard('{Enter}')
    expect(tagCalls).toEqual([])
  })

  it('offers only the bulk actions that can apply to what is selected', async () => {
    const user = userEvent.setup()
    mount({
      'GET /api/artifacts': listHandler([
        artifact('r1', 'Read only', 'draft'),
        artifact('r2', 'Also read only', 'final', { i_watch: true }),
      ]),
    })
    await screen.findByText('Read only')
    await user.click(screen.getByRole('checkbox', { name: 'Select all shown' }))
    const bar = screen.getByRole('region', { name: 'Selected artifacts' })
    expect(within(bar).queryByRole('button', { name: 'Mark as final' })).not.toBeInTheDocument()
    expect(within(bar).queryByRole('button', { name: 'Move to trash' })).not.toBeInTheDocument()
    expect(within(bar).getByRole('button', { name: 'Watch' })).toBeEnabled()
    expect(within(bar).getByRole('button', { name: 'Add tag…' })).toBeEnabled()
  })

  it('starts as a grid on every tab and remembers a switch to the list everywhere', async () => {
    window.localStorage.removeItem('agnes.artifacts-filters.layout')
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    expect(document.querySelectorAll('.index-card').length).toBeGreaterThan(0)
    await user.click(screen.getByRole('button', { name: /^Display/ }))
    await user.click(await screen.findByRole('radio', { name: 'List' }))
    await waitFor(() => expect(document.querySelectorAll('.index-card')).toHaveLength(0))
    expect(window.localStorage.getItem('agnes.artifacts-filters.layout')).toBe('list')
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('button', { name: 'Save as view' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'My work' }))
    await waitFor(() => expect(history.location.search).toContain('view=mine'))
    expect(document.querySelectorAll('.index-card')).toHaveLength(0)
  })

  it('shows a read-only preview of each artifact in the grid, through a one-time code', async () => {
    window.localStorage.setItem('agnes.artifacts-filters.layout', 'grid')
    const minted: string[] = []
    mount({
      'GET /api/artifacts': listHandler([
        artifact('g1', 'Rough notes', 'draft', { head_version: 1 }),
        artifact('g2', 'No versions yet', 'draft'),
      ]),
      'POST /api/artifacts/g1/embed-codes': async (req) => {
        minted.push(new URL(req.url).pathname)
        return json({ codes: { '1': 'one-time' }, expires_in: 120 })
      },
    })
    await screen.findByText('Rough notes')
    await waitFor(() =>
      expect(document.querySelectorAll('[data-preview] iframe').length).toBeGreaterThan(0),
    )
    const frame = document.querySelector<HTMLIFrameElement>('[data-preview] iframe')!
    expect(frame.getAttribute('src')).toMatch(
      /^https:\/\/artifacts\.example\.com\/p\/[^/]+\/v\/1\/embed\?c=one-time$/,
    )
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts')
    expect(frame.tabIndex).toBe(-1)
    expect(minted).toEqual(['/api/artifacts/g1/embed-codes'])
    expect(document.querySelectorAll('[data-preview="unavailable"]')).toHaveLength(1)
  })

  it('opens the artifact from a click anywhere on its grid card, and toggles the selection instead while selecting', async () => {
    window.localStorage.setItem('agnes.artifacts-filters.layout', 'grid')
    const open = vi.spyOn(window, 'open').mockReturnValue(null)
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    await user.click(screen.getByText('Rough notes summary'))
    expect(open).toHaveBeenCalledWith(
      'https://artifacts.example.com/p/d1',
      '_blank',
      'noopener,noreferrer',
    )
    const title = screen.getByRole('link', { name: 'Rough notes' })
    expect(title).toHaveAttribute('href', 'https://artifacts.example.com/p/d1')
    expect(title).toHaveAttribute('target', '_blank')
    const checkbox = screen.getByRole('checkbox', { name: 'Select Rough notes' })
    await user.click(checkbox)
    expect(await screen.findByRole('region', { name: 'Selected artifacts' })).toBeInTheDocument()
    await user.click(screen.getByText('Rough notes summary'))
    expect(checkbox).not.toBeChecked()
    await user.click(screen.getByRole('checkbox', { name: 'Select Pricing sketch' }))
    await user.click(title)
    expect(checkbox).toBeChecked()
    expect(open).toHaveBeenCalledTimes(1)
    expect(history.location.search).not.toContain('sel=')
    open.mockRestore()
  })

  it('lists content systems in their own tab, document types before writing styles', async () => {
    const user = userEvent.setup()
    const { history } = mount({
      'GET /api/content-systems': () =>
        json({
          content_systems: [
            {
              ref: 'agnes/plain-language@1',
              kind: 'starter',
              content_kind: 'style',
              title: 'Plain language',
              purpose: 'Short sentences.',
              publisher: 'Agnes (built in)',
              provenance: 'built in',
              digest: 'd1',
              sections: [],
            },
            {
              ref: 'agnes/data-report@2',
              kind: 'starter',
              content_kind: 'structure',
              title: 'Data report',
              purpose: 'Explain what the data supports.',
              publisher: 'Agnes (built in)',
              provenance: 'built in',
              digest: 'd2',
              when_to_use: 'A report built on numbers.',
              sections: [{ id: 'lead', title: 'Lead', presence: 'required' }],
            },
          ],
        }),
      'GET /api/content-systems/agnes/data-report%402': () =>
        json({
          ref: 'agnes/data-report@2',
          kind: 'starter',
          content_kind: 'structure',
          title: 'Data report',
          purpose: 'Explain what the data supports.',
          publisher: 'Agnes (built in)',
          provenance: 'built in',
          digest: 'd2',
          payload: { when_not_to_use: 'Proposing a system change.' },
          brief: '',
          notice: '',
        }),
    })
    await screen.findByText('Rough notes')
    await user.click(screen.getByRole('link', { name: /Content systems/ }))
    await waitFor(() => expect(history.location.search).toContain('view=content-systems'))
    const report = await screen.findByRole('link', { name: 'Data report' })
    expect(
      screen
        .getByText('Document types')
        .compareDocumentPosition(screen.getByText('Writing styles')),
    ).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
    expect(screen.queryByRole('button', { name: 'Filter' })).not.toBeInTheDocument()
    await user.click(report)
    await waitFor(() => expect(history.location.search).toContain('sel=data-report'))
    const details = await screen.findByRole('complementary', { name: 'Document type' })
    expect(within(details).getByText('A report built on numbers.')).toBeInTheDocument()
    expect(await within(details).findByText('Proposing a system change.')).toBeInTheDocument()
    await user.click(within(details).getByRole('button', { name: 'Use in new artifact' }))
    const dialog = await screen.findByRole('dialog', { name: 'New artifact' })
    expect(
      await within(dialog).findByRole('combobox', { name: 'Document type' }),
    ).toHaveTextContent('Data report')
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('button', { name: 'Add worked examples' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Add content system' }))
    expect(await screen.findByRole('dialog', { name: 'Add content system' })).toBeInTheDocument()
  }, 20_000)

  it('the content systems tab lists every content system, past one page', async () => {
    const rows = Array.from({ length: 250 }, (_, i) => ({
      ref: `store/system-${i}@1`,
      kind: 'store',
      content_kind: 'style',
      title: `System ${i}`,
      purpose: 'A style.',
      publisher: 'ada@example.com',
      provenance: 'store',
      digest: `d${i}`,
      sections: [],
    }))
    mount(
      {
        'GET /api/content-systems': (req) => {
          const url = new URL(req.url)
          const limit = Number(url.searchParams.get('limit'))
          const offset = Number(url.searchParams.get('offset'))
          return json({ content_systems: rows.slice(offset, offset + limit) })
        },
      },
      '/artifacts?view=content-systems',
    )
    expect(await screen.findByText('System 249')).toBeInTheDocument()
  })

  it('an admin imports the worked examples from the content systems tab', async () => {
    const user = userEvent.setup()
    let imports = 0
    mount(
      {
        'GET /api/content-systems': () => json({ content_systems: [] }),
        'POST /api/admin/content-systems/import-examples': () => {
          imports += 1
          return json({
            imported: ['runbook', 'showcase'],
            updated: [],
            skipped: [],
            conflicts: [],
          })
        },
      },
      '/artifacts?view=content-systems',
      true,
    )
    await user.click(await screen.findByRole('button', { name: 'Add worked examples' }))
    await waitFor(() => expect(imports).toBe(1))
  })

  it('offers Save as view when only the display of a built-in tab changed', async () => {
    const user = userEvent.setup()
    mount()
    await screen.findByText('Rough notes')
    expect(screen.queryByRole('button', { name: 'Save as view' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /^Display/ }))
    await user.click(await screen.findByRole('combobox', { name: 'Grouping' }))
    await user.click(await screen.findByRole('option', { name: 'Status' }))
    await user.keyboard('{Escape}')
    expect(await screen.findByRole('button', { name: 'Save as view' })).toBeInTheDocument()
  }, 20_000)

  it('Display groups the list and hides what you do not want on each row, and remembers it', async () => {
    const user = userEvent.setup()
    mount()
    await screen.findByText('Rough notes')
    expect(screen.getByText('Rough notes summary')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /^Display/ }))
    await user.click(await screen.findByRole('checkbox', { name: 'Summary' }))
    expect(screen.queryByText('Rough notes summary')).not.toBeInTheDocument()
    await user.click(screen.getByRole('combobox', { name: 'Grouping' }))
    await user.click(await screen.findByRole('option', { name: 'Status' }))
    const drafts = await screen.findByRole('button', { name: /^Draft,?\s*2$/ })
    expect(drafts).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('button', { name: /^Final,?\s*1$/ })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    await user.click(drafts)
    expect(drafts).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('Rough notes')).not.toBeInTheDocument()
    const saved = JSON.parse(window.localStorage.getItem('agnes.artifacts-filters.display') ?? '{}')
    expect({ ...saved, hidden: [...saved.hidden].sort() }).toEqual({
      group: 'status',
      hidden: ['created', 'opens', 'summary'],
      shown: [],
    })
  }, 20_000)

  it('filters by several tags, matching all of them unless switched to any', async () => {
    const user = userEvent.setup()
    mount(
      {
        'GET /api/artifacts': listHandler([
          artifact('a1', 'Both tags', 'draft', { my_tags: ['board', 'q3'] }),
          artifact('a2', 'Board only', 'draft', { my_tags: ['board'] }),
          artifact('a3', 'Q3 only', 'draft', { my_tags: ['q3'] }),
        ]),
      },
      '/artifacts?tags=board,q3',
    )
    await screen.findByText('Both tags')
    expect(screen.queryByText('Board only')).not.toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /Edit filter — Tags, all of: board, q3/ }),
    ).toBeInTheDocument()
    await waitFor(() => expect(listRequests().at(-1)?.get('tag')).toBe('board'))
    await user.click(screen.getByRole('button', { name: /Edit filter — Tags/ }))
    await user.click(await screen.findByRole('radio', { name: 'Any' }))
    expect(await screen.findByText('Board only')).toBeInTheDocument()
    expect(screen.getByText('Q3 only')).toBeInTheDocument()
    await waitFor(() => expect(listRequests().at(-1)?.get('tag')).toBeNull())
  }, 20_000)

  it('keeps Any when it is chosen before a tag is ticked, and offers every tag', async () => {
    const user = userEvent.setup()
    mount({
      'GET /api/artifacts': listHandler([
        artifact('a1', 'Board one', 'draft', { my_tags: ['board'] }),
        artifact('a2', 'Q3 one', 'draft', { my_tags: ['q3'] }),
      ]),
    })
    await screen.findByText('Board one')
    await user.keyboard('f')
    const menu = await screen.findByRole('menu', { name: 'Filter artifacts' })
    await user.click(within(menu).getByRole('button', { name: /^Tags/ }))
    await user.click(await within(menu).findByRole('radio', { name: 'Any' }))
    await waitFor(() => expect(within(menu).getByRole('radio', { name: 'Any' })).toBeChecked())
    await user.click(within(menu).getByRole('checkbox', { name: /board/ }))
    await user.click(within(menu).getByRole('checkbox', { name: /q3/ }))
    expect(await screen.findByText('Q3 one')).toBeInTheDocument()
    expect(screen.getByText('Board one')).toBeInTheDocument()
    expect(listRequests().at(-1)?.get('tag')).toBeNull()
  }, 20_000)

  it('opens the full page from the details with the expand button', async () => {
    mount(
      { 'GET /api/artifacts/f1/versions': () => json({ data: [], head_version: 1 }) },
      '/artifacts?sel=f1',
    )
    const drawer = await screen.findByRole('complementary', { name: 'Artifact details' })
    const link = await within(drawer).findByRole('link', { name: 'Open details and settings page' })
    expect(link.getAttribute('href')).toMatch(/^\/artifacts\/f1\?return=/)
  })

  it('drops a selected row from the count once it leaves the list', async () => {
    const user = userEvent.setup()
    const { history } = mount({}, '/artifacts')
    await screen.findByText('Rough notes')
    await user.click(screen.getByRole('checkbox', { name: 'Select Rough notes' }))
    expect(screen.getByRole('region', { name: 'Selected artifacts' })).toHaveTextContent(
      '1 selected',
    )
    await history.push('/artifacts?state=Final')
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: 'Selected artifacts' })).not.toBeInTheDocument(),
    )
  })

  it('offers All on instance only to admins, and falls back for everyone else', async () => {
    mount({}, '/artifacts?view=instance')
    await screen.findByText('Rough notes')
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('All I can see')
    expect(screen.queryByRole('link', { name: /All on instance/ })).not.toBeInTheDocument()
    cleanup()
    mount({}, '/artifacts', true)
    await screen.findByText('Rough notes')
    expect(screen.getAllByRole('link', { name: /All on instance/ }).length).toBeGreaterThan(0)
  })

  it('an editor can mark a draft as final from the row menu', async () => {
    const user = userEvent.setup()
    const patches: unknown[] = []
    mount({
      'GET /api/artifacts': listHandler([
        artifact('d9', 'Board pack', 'draft', {
          capabilities: { edit: true, share: true, ask_agnes: false, public_links: true },
        }),
      ]),
      'PATCH /api/artifacts/*': async (req) => {
        patches.push(await req.json())
        return json({})
      },
    })
    await screen.findByText('Board pack')
    await user.click(screen.getByRole('button', { name: 'Actions for Board pack' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Mark as final' }))
    await waitFor(() => expect(patches).toEqual([{ status: 'final' }]))
  })

  it('an empty trash says so', async () => {
    mount({ 'GET /api/artifacts': listHandler([]) }, '/artifacts?status=trashed')
    expect(await screen.findByText(/Trash is empty\./)).toBeInTheDocument()
  })

  it('searches as you type, without pressing Enter', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    await user.type(screen.getByRole('searchbox', { name: 'Search artifacts' }), 'notes')
    await waitFor(() => expect(history.location.search).toContain('q=notes'), { timeout: 2000 })
  })

  it('keeps the space between words while the search applies', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    const box = screen.getByRole('searchbox', { name: 'Search artifacts' })
    await user.type(box, 'sales ')
    await waitFor(() => expect(history.location.search).toContain('q=sales'), { timeout: 2000 })
    await user.type(box, 'report')
    expect(box).toHaveValue('sales report')
    await waitFor(() => expect(history.location.search).toContain('sales+report'), {
      timeout: 2000,
    })
  })

  it('a link with filters the server rejects offers to clear them', async () => {
    mount({ 'GET /api/artifacts': () => json({ detail: 'bad tag' }, 400) }, '/artifacts?tag=x')
    expect(await screen.findByText(/These filters could not be applied\./)).toBeInTheDocument()
  })

  it('Clear all removes every filter chip, status and data included, and keeps the view', async () => {
    const user = userEvent.setup()
    const { history } = mount({}, '/artifacts?view=mine&state=Draft&topic=pricing&data=Live%20data')
    await screen.findByText('Pricing sketch')
    await user.click(screen.getByRole('button', { name: 'Clear all' }))
    await waitFor(() => expect(history.location.search).toBe('?view=mine'), { timeout: 1500 })
  })

  it('Data filters artifacts that load live data', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    await user.keyboard('f')
    const menu = await screen.findByRole('menu', { name: 'Filter artifacts' })
    await user.click(within(menu).getByRole('button', { name: /^Data/ }))
    await user.click(within(menu).getByRole('checkbox', { name: /^Live data/ }))
    await waitFor(() => expect(history.location.search).toContain('data=Live+data'))
    expect(screen.queryByText('Rough notes')).not.toBeInTheDocument()
    expect(screen.getByText('Pricing sketch')).toBeInTheDocument()
  })

  it('view tabs replace the sidebar and switching view starts from its own filters', async () => {
    const user = userEvent.setup()
    const { history } = mount({}, '/artifacts?topic=pricing')
    await screen.findByText('Rough notes')
    const tabs = screen.getByRole('navigation', { name: 'Views' })
    expect(within(tabs).getByRole('link', { name: 'All I can see' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(within(tabs).getByRole('link', { name: 'Design systems' })).toBeInTheDocument()
    expect(within(tabs).getByRole('link', { name: 'Trash' })).toBeInTheDocument()
    expect(screen.queryByRole('complementary', { name: 'Artifacts sections' })).toBeNull()
    await user.click(within(tabs).getByRole('link', { name: 'Watching' }))
    await waitFor(() => expect(history.location.search).toBe('?watching=true'))
  })

  it('editing a changed view says so and saves its name and filters together', async () => {
    const user = userEvent.setup()
    window.localStorage.setItem(
      'agnes.artifacts-filters.views.u-me',
      JSON.stringify([
        {
          id: 'v1',
          name: 'Pricing',
          search: { topic: 'pricing' },
          display: { group: 'none', hidden: ['created'] },
        },
      ]),
    )
    mount({}, '/artifacts?v=v1&topic=pricing&state=Draft')
    await screen.findByText('Rough notes')
    const tabs = screen.getByRole('navigation', { name: 'Views' })
    await user.click(within(tabs).getByRole('button', { name: 'Edit view Pricing' }))
    const card = screen.getByRole('region', { name: 'Edit view' })
    expect(within(card).getByText(/Includes changes you have not saved yet/)).toBeInTheDocument()
    const name = within(card).getByRole('textbox', { name: 'View name' })
    await user.clear(name)
    await user.type(name, 'Pricing drafts')
    await user.click(within(card).getByRole('button', { name: 'Save view' }))
    const stored = JSON.parse(
      window.localStorage.getItem('agnes.artifacts-filters.views.u-me') ?? '[]',
    )
    expect(stored[0]).toMatchObject({
      name: 'Pricing drafts',
      search: { topic: 'pricing', state: 'Draft' },
    })
  })

  it('keeps unsaved changes to a view across tabs and marks the tab', async () => {
    const user = userEvent.setup()
    window.localStorage.setItem(
      'agnes.artifacts-filters.views.u-me',
      JSON.stringify([
        {
          id: 'v1',
          name: 'Pricing',
          search: { topic: 'pricing' },
          display: { group: 'none', hidden: ['created'] },
        },
      ]),
    )
    const { history } = mount({}, '/artifacts?v=v1&topic=pricing&state=Draft')
    await screen.findByText('Rough notes')
    const tabs = screen.getByRole('navigation', { name: 'Views' })
    expect(
      within(tabs).getByRole('img', { name: 'Pricing has unsaved changes' }),
    ).toBeInTheDocument()
    await user.click(within(tabs).getByRole('link', { name: 'My work' }))
    await waitFor(() => expect(history.location.search).toBe('?view=mine'))
    expect(
      within(tabs).getByRole('img', { name: 'Pricing has unsaved changes' }),
    ).toBeInTheDocument()
    await user.click(within(tabs).getByRole('link', { name: /Pricing/ }))
    await waitFor(() => expect(history.location.search).toContain('state=Draft'))
    await user.click(screen.getByRole('button', { name: 'Reset' }))
    await waitFor(() => expect(history.location.search).not.toContain('state=Draft'))
    expect(within(tabs).queryByRole('img', { name: 'Pricing has unsaved changes' })).toBeNull()
  })

  it('brings a deleted view back with Undo, and explains a link to a view this browser lacks', async () => {
    const user = userEvent.setup()
    window.localStorage.setItem(
      'agnes.artifacts-filters.views.u-me',
      JSON.stringify([
        {
          id: 'v1',
          name: 'Pricing',
          search: { topic: 'pricing' },
          display: { group: 'none', hidden: ['created'] },
        },
      ]),
    )
    mount({}, '/artifacts?v=v1&topic=pricing')
    await screen.findByText('Rough notes')
    const tabs = screen.getByRole('navigation', { name: 'Views' })
    await user.click(within(tabs).getByRole('button', { name: 'Edit view Pricing' }))
    const card = screen.getByRole('region', { name: 'Edit view' })
    await user.click(within(card).getAllByRole('button', { name: 'Delete view' })[0] as HTMLElement)
    const dialog = await screen.findByRole('dialog', { name: 'Delete this view?' })
    await waitFor(() => expect(dialog).toContainElement(document.activeElement as HTMLElement))
    await user.click(within(dialog).getByRole('button', { name: 'Delete view' }))
    await waitFor(() => expect(within(tabs).queryByRole('link', { name: /Pricing/ })).toBeNull())
    const note = await screen.findByText('Deleted the view “Pricing”')
    await user.click(
      within(note.closest('li') as HTMLElement).getByRole('button', { name: 'Undo' }),
    )
    expect(await within(tabs).findByRole('link', { name: /Pricing/ })).toBeInTheDocument()
    cleanup()
    window.localStorage.clear()
    mount({}, '/artifacts?v=gone&topic=pricing')
    expect(await screen.findByText(/saved view that is not in this browser/)).toBeInTheDocument()
  })

  it('saves the current filters as a view, reopens it, notices changes and deletes it', async () => {
    const user = userEvent.setup()
    const { history } = mount({}, '/artifacts?view=mine&topic=pricing')
    await screen.findByText('Quarterly review')
    await user.click(screen.getByRole('button', { name: 'Save as view' }))
    const form = screen.getByRole('region', { name: 'New view' })
    const card = screen.getByRole('region', { name: 'New view' })
    expect(
      within(card).getByRole('button', { name: 'Edit filter — Topic: pricing' }),
    ).toBeInTheDocument()
    await user.type(within(form).getByRole('textbox', { name: 'View name' }), 'Pricing work')
    await user.click(within(form).getByRole('button', { name: 'Create view' }))
    const tabs = screen.getByRole('navigation', { name: 'Views' })
    const tab = await within(tabs).findByRole('link', { name: 'Pricing work' })
    expect(tab).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Pricing work')
    expect(history.location.search).toMatch(/v=v/)
    const stored = JSON.parse(
      window.localStorage.getItem('agnes.artifacts-filters.views.u-me') ?? '[]',
    ) as { name: string; search: Record<string, string> }[]
    expect(stored).toEqual([
      expect.objectContaining({ name: 'Pricing work', search: { view: 'mine', topic: 'pricing' } }),
    ])
    expect(screen.queryByRole('button', { name: 'Save view' })).not.toBeInTheDocument()
    await user.click(within(tabs).getByRole('button', { name: 'New view' }))
    const second = screen.getByRole('region', { name: 'New view' })
    await user.type(within(second).getByRole('textbox', { name: 'View name' }), 'pricing WORK')
    expect(within(second).getByRole('alert')).toHaveTextContent('You already have a view called')
    expect(within(second).getByRole('button', { name: 'Create view' })).toBeDisabled()
    await user.click(within(second).getByRole('button', { name: 'Cancel' }))
    await user.click(screen.getByRole('button', { name: 'Clear Topic filter' }))
    expect(await screen.findByRole('button', { name: 'Save view' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Reset' }))
    await waitFor(() => expect(history.location.search).toContain('topic=pricing'))
    await user.click(within(tabs).getByRole('link', { name: 'All I can see' }))
    await waitFor(() => expect(history.location.search).toBe(''))
    await user.click(within(tabs).getByRole('link', { name: 'Pricing work' }))
    await waitFor(() => expect(history.location.search).toContain('topic=pricing'))
    await user.click(within(tabs).getByRole('button', { name: 'Edit view Pricing work' }))
    await user.click(
      within(screen.getByRole('region', { name: 'Edit view' })).getAllByRole('button', {
        name: 'Delete view',
      })[0] as HTMLElement,
    )
    await user.click(
      within(await screen.findByRole('dialog', { name: 'Delete this view?' })).getByRole('button', {
        name: 'Delete view',
      }),
    )
    await waitFor(() =>
      expect(within(tabs).queryByRole('link', { name: 'Pricing work' })).toBeNull(),
    )
    expect(history.location.search).toBe('?view=mine')
  }, 20_000)

  it('shows your private tags on the row', async () => {
    mount({
      'GET /api/artifacts': listHandler([
        artifact('t1', 'Tagged', 'draft', { my_tags: ['partners'] }),
      ]),
    })
    await screen.findByText('Tagged')
    expect(within(rowOf('Tagged')).getByText('partners')).toBeInTheDocument()
  })
})
