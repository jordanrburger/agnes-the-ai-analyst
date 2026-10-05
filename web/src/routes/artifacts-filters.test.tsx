import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../api/client'
import type { Bootstrap } from '../bootstrap'
import { createAppRouter } from '../router'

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
    capabilities: { edit: false, share: false, ask_agnes: false },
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
    capabilities: { edit: true, share: true, ask_agnes: false },
  }),
]

function listHandler(rows = ROWS): Handler {
  return (req) => {
    const status = new URL(req.url).searchParams.get('status')
    const data = status ? rows.filter((r) => r.status === status) : rows
    return json({ data, total: data.length, limit: 25, offset: 0, view: 'all' })
  }
}

function mount(
  overrides: Record<string, Handler> = {},
  url = '/artifacts-filters',
  isAdmin = false,
) {
  handlers.set('GET /api/artifacts', listHandler())
  handlers.set('GET /api/artifacts/facets', () => json(FACETS))
  handlers.set('GET /api/ui-previews/artifacts-filters', () =>
    json({ key: 'artifacts-filters', enabled: true, my_feedback: null }),
  )
  handlers.set('POST /api/ui-previews/artifacts-filters/visit', () =>
    json({ key: 'artifacts-filters', enabled: true, my_feedback: null }),
  )
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: 'u-me', email: 'ada@example.com', name: 'Ada', is_admin: isAdmin },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/artifacts-filters',
    routes: [{ path: '/artifacts-filters', spa: true }],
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
}

function rowOf(title: string) {
  return screen.getByText(title).closest('tr') as HTMLElement
}

describe('ArtifactsFiltersPage', () => {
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

  it('the status switch narrows to finals and lands in the URL', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    await user.click(screen.getByRole('radio', { name: /^Final/ }))
    await waitFor(() => expect(history.location.search).toContain('status=final'))
    await waitFor(() => expect(screen.queryByText('Rough notes')).not.toBeInTheDocument())
    expect(screen.getByText('Quarterly review')).toBeInTheDocument()
  })

  it('Sort says what is applied and changes it', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    await user.click(screen.getByRole('button', { name: 'Sort by Last edited' }))
    await user.click(await screen.findByRole('menuitemradio', { name: 'Title' }))
    await waitFor(() => expect(history.location.search).toContain('sort=title'))
    expect(await screen.findByRole('button', { name: 'Sort by Title' })).toBeInTheDocument()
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
  })

  it('restores the place and filters from the URL, including old live=1 links', async () => {
    mount({}, '/artifacts-filters?view=mine&agent=Research%20agent&live=1')
    await screen.findByText('Pricing sketch')
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('My work')
    expect(screen.queryByText('Rough notes')).not.toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Edit filter — Agent: Research agent' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Live data/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(listRequests().at(-1)?.get('view')).toBe('mine')
  })

  it('when nothing matches it names the filter to remove and how many that would show', async () => {
    const user = userEvent.setup()
    const { history } = mount({}, '/artifacts-filters?topic=pricing&owner=Nobody')
    expect(
      await screen.findByText(/Removing “Owner: Nobody” would show 3 artifacts\./),
    ).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Remove “Owner: Nobody”' }))
    await waitFor(() => expect(history.location.search).not.toContain('owner='))
    expect(history.location.search).toContain('topic=pricing')
  })

  it('a new user sees what an artifact is, how to make one, and no empty toolbar', async () => {
    mount({ 'GET /api/artifacts': listHandler([]) })
    expect(await screen.findByText(/No artifacts yet\./)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'New artifact' })).toHaveAttribute(
      'href',
      '/artifacts?new=1',
    )
    expect(screen.queryByRole('searchbox', { name: 'Search artifacts' })).not.toBeInTheDocument()
  })

  it('Sent to me keeps what was sent to you or your groups', async () => {
    const shared = [
      artifact('s1', 'Team plan', 'draft', { access_label: 'selected' }),
      artifact('s2', 'Company handbook', 'final', { access_label: 'everyone' }),
      artifact('s3', 'Pricing for you', 'final', {
        access_label: 'everyone',
        shared_directly: true,
      }),
    ]
    mount({ 'GET /api/artifacts': listHandler(shared) }, '/artifacts-filters?view=shared')
    await screen.findByText('Team plan')
    expect(screen.getByText('Pricing for you')).toBeInTheDocument()
    expect(screen.queryByText('Company handbook')).not.toBeInTheDocument()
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
    expect(await screen.findByText('Executive Report')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Style guide/ })).toHaveAttribute(
      'href',
      'https://artifacts.example.com/ds/exec-report',
    )
    await user.click(screen.getByRole('button', { name: 'New design system' }))
    await user.type(await screen.findByLabelText('Name'), 'Board pack')
    expect(screen.getByLabelText('Short name for links')).toHaveValue('board-pack')
    await user.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() =>
      expect(created).toEqual([{ slug: 'board-pack', name: 'Board pack', description: null }]),
    )
  })

  it('clicking a row opens its details beside the list, where you can rename and tag it', async () => {
    const user = userEvent.setup()
    const patches: unknown[] = []
    const tagCalls: unknown[] = []
    const { history } = mount({
      'GET /api/artifacts': listHandler([
        artifact('d9', 'Board pack', 'draft', {
          capabilities: { edit: true, share: true, ask_agnes: false },
        }),
      ]),
      'GET /api/artifacts/d9/versions': () =>
        json({ data: [{ number: 2, note: 'Added Q3' }], head_version: 2, may_publish: true }),
      'PATCH /api/artifacts/*': async (req) => {
        patches.push(await req.json())
        return json({})
      },
      'PUT /api/artifacts/d9/tags': async (req) => {
        tagCalls.push(await req.json())
        return json({ tags: ['board'] })
      },
    })
    await screen.findByText('Board pack')
    await user.click(screen.getByText('Board pack summary'))
    await waitFor(() => expect(history.location.search).toContain('sel=d9'))
    const drawer = await screen.findByRole('complementary', { name: 'Artifact details' })
    expect(within(drawer).getByRole('heading', { level: 2 })).toHaveTextContent('Board pack')
    expect(await within(drawer).findByText('Added Q3')).toBeInTheDocument()
    await user.click(within(drawer).getByRole('button', { name: 'Rename' }))
    const titleInput = within(drawer).getByRole('textbox', { name: 'Title' })
    await user.clear(titleInput)
    await user.type(titleInput, 'Board pack October{Enter}')
    await waitFor(() => expect(patches).toContainEqual({ title: 'Board pack October' }))
    await user.type(within(drawer).getByRole('textbox', { name: 'Add a tag' }), 'Board{Enter}')
    await waitFor(() => expect(tagCalls).toEqual([{ add: ['board'] }]))
    ;(document.activeElement as HTMLElement | null)?.blur()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(history.location.search).not.toContain('sel='))
  }, 20_000)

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

  it('selects several artifacts and marks the ones you can edit as final in one go', async () => {
    const user = userEvent.setup()
    const patched: string[] = []
    mount({
      'GET /api/artifacts': listHandler([
        artifact('e1', 'Mine one', 'draft', {
          capabilities: { edit: true, share: true, ask_agnes: false },
        }),
        artifact('e2', 'Mine two', 'draft', {
          capabilities: { edit: true, share: true, ask_agnes: false },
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
    await user.click(within(bar).getByRole('button', { name: 'Mark final' }))
    await waitFor(() => expect(patched.sort()).toEqual(['/api/artifacts/e1', '/api/artifacts/e2']))
    expect(await screen.findByText(/1 artifact left as it was/)).toBeInTheDocument()
  })

  it('drops a selected row from the count once it leaves the list', async () => {
    const user = userEvent.setup()
    mount({}, '/artifacts-filters')
    await screen.findByText('Rough notes')
    await user.click(screen.getByRole('checkbox', { name: 'Select Rough notes' }))
    expect(screen.getByRole('region', { name: 'Selected artifacts' })).toHaveTextContent(
      '1 selected',
    )
    await user.click(screen.getByRole('radio', { name: /^Final/ }))
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: 'Selected artifacts' })).not.toBeInTheDocument(),
    )
  })

  it('offers All on instance only to admins, and falls back for everyone else', async () => {
    mount({}, '/artifacts-filters?view=instance')
    await screen.findByText('Rough notes')
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('All I can see')
    expect(screen.queryByRole('link', { name: /All on instance/ })).not.toBeInTheDocument()
    cleanup()
    mount({}, '/artifacts-filters', true)
    await screen.findByText('Rough notes')
    expect(screen.getAllByRole('link', { name: /All on instance/ }).length).toBeGreaterThan(0)
  })

  it('an editor can mark a draft as final from the row menu', async () => {
    const user = userEvent.setup()
    const patches: unknown[] = []
    mount({
      'GET /api/artifacts': listHandler([
        artifact('d9', 'Board pack', 'draft', {
          capabilities: { edit: true, share: true, ask_agnes: false },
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
    mount({ 'GET /api/artifacts': listHandler([]) }, '/artifacts-filters?status=trashed')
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
    mount(
      { 'GET /api/artifacts': () => json({ detail: 'bad tag' }, 400) },
      '/artifacts-filters?tag=x',
    )
    expect(await screen.findByText(/These filters could not be applied\./)).toBeInTheDocument()
  })

  it('Clear all removes the filter chips and keeps the status tab and the Live data switch', async () => {
    const user = userEvent.setup()
    const { history } = mount({}, '/artifacts-filters?status=draft&topic=pricing&live=1')
    await screen.findByText('Pricing sketch')
    expect(screen.queryByText('Rough notes')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Clear all' }))
    await waitFor(() => expect(history.location.search).toBe('?status=draft&live=true'), {
      timeout: 1500,
    })
  })

  it('Live data is one switch with a count, and turning it on narrows the list', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    const toggle = screen.getByRole('button', { name: 'Live data 1' })
    expect(toggle).toHaveAttribute('aria-pressed', 'false')
    await user.click(toggle)
    await waitFor(() => expect(history.location.search).toContain('live=true'))
    expect(screen.queryByText('Rough notes')).not.toBeInTheDocument()
    expect(screen.getByText('Pricing sketch')).toBeInTheDocument()
  })

  it('your tags sit in their own sidebar section and open as their own list', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    const tagsToggle = screen
      .getAllByRole('button', { name: /^Tags/ })
      .find((b) => b.hasAttribute('aria-expanded')) as HTMLElement
    expect(tagsToggle).toHaveAttribute('aria-expanded', 'true')
    await user.click(screen.getAllByRole('link', { name: /^to-read/ })[0] as HTMLElement)
    await waitFor(() => expect(history.location.search).toContain('tag=to-read'))
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('to-read')
    await waitFor(() => expect(listRequests().at(-1)?.get('tag')).toBe('to-read'))
  })

  it('shows your private tags on the row', async () => {
    mount({
      'GET /api/artifacts': listHandler([
        artifact('t1', 'Tagged', 'draft', { my_tags: ['partners'] }),
      ]),
    })
    await screen.findByText('Tagged')
    expect(within(rowOf('Tagged')).getByText('partners')).toBeInTheDocument()
  })

  it('records the visit under its own preview key', async () => {
    mount()
    await screen.findByText('Rough notes')
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.method === 'POST' &&
            new URL(r.url).pathname === '/api/ui-previews/artifacts-filters/visit',
        ),
      ).toBe(true),
    )
  })
})
