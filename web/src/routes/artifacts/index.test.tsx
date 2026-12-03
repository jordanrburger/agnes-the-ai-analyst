import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import { artifactsFiltersApi } from '../../features/artifacts-filters/api'
import {
  prepareArtifactsFirstPage,
  takePreparedArtifactsFirstPage,
} from '../../features/artifacts-filters/firstPage'
import { pagedListQuery } from '../../features/artifacts-filters/state'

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
    const target =
      typeof input === 'string' && input.startsWith('/') ? `http://localhost${input}` : input
    const req = new Request(target, init)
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
  delete document.documentElement.dataset.look
})

function lookNext() {
  document.documentElement.dataset.look = 'next'
}

function activeView() {
  return within(screen.getByRole('navigation', { name: 'Views' })).getByRole('link', {
    current: 'page',
  })
}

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
    capabilities: {
      edit: false,
      share: false,
      ask_agnes: false,
      public_links: true,
    },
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
    capabilities: {
      edit: true,
      share: true,
      ask_agnes: false,
      public_links: true,
    },
  }),
]

function listHandler(rows = ROWS): Handler {
  return (req) => {
    const status = new URL(req.url).searchParams.get('status')
    const data = status ? rows.filter((r) => r.status === status) : rows
    return json({
      data,
      total: data.length,
      limit: 25,
      offset: 0,
      view: 'all',
    })
  }
}

function mount(
  overrides: Record<string, Handler> = {},
  url = '/artifacts',
  isAdmin = false,
  appsMerged = true,
  webEditor = false,
  viewer = false,
  sheets = false,
  settings: Record<string, unknown> = {},
) {
  handlers.set('GET /api/artifacts', listHandler())
  handlers.set('GET /api/artifacts/facets', () => json(FACETS))
  handlers.set('GET /api/data-apps', () => json([]))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: {
      id: 'u-me',
      email: 'ada@example.com',
      name: 'Ada',
      is_admin: isAdmin,
    },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/artifacts',
    routes: [{ path: '/artifacts', spa: true }],
    artifacts: {
      public_links: true,
      default_visibility: 'instance',
      host: null,
      apps: appsMerged,
      viewer,
      web_editor: webEditor,
      sheets,
      ...settings,
    },
  }
  const history = createMemoryHistory({ initialEntries: [url] })
  const router = createAppRouter(bootstrap, api, history)
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return { history, router, queryClient, api }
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
  it.each(['same identity', 'changed identity', 'changed grouping'])(
    'uses the pending Home list download under %s',
    async (scenario) => {
      document.cookie = 'agnes_ident=original; path=/'
      const client = new QueryClient()
      const api = createApiClient('csrf-test', 'http://localhost')
      let deliver = () => {}
      handlers.set(
        'GET /api/artifacts',
        (request) =>
          new Promise((resolve) => {
            deliver = () => {
              const response = listHandler()(request) as Response
              response.headers.set('X-Agnes-Ident', 'original')
              resolve(response)
            }
          }),
      )
      try {
        const prepared = prepareArtifactsFirstPage(client, api, 'original', false)
        await waitFor(() => expect(listRequests()).toHaveLength(1))
        if (scenario === 'changed grouping')
          localStorage.setItem('agnes.artifacts-filters.display', JSON.stringify({ group: 'kind' }))
        const adopted = takePreparedArtifactsFirstPage(
          client,
          artifactsFiltersApi(api),
          pagedListQuery({}, false),
        )
        if (scenario === 'changed identity') document.cookie = 'agnes_ident=changed; path=/'
        deliver()
        const page = await adopted
        await prepared
        expect(listRequests()).toHaveLength(1)
        if (scenario === 'same identity')
          expect(page?.data.map((row) => row.id)).toEqual(['d1', 'd2', 'f1'])
        else expect(page).toBeUndefined()
      } finally {
        client.clear()
        document.cookie = 'agnes_ident=; Max-Age=0; path=/'
      }
    },
  )

  it.each(['ready', 'pending', 'changed identity', 'failed'])(
    'handles a %s first page started by the document',
    async (state) => {
      const originalUrl = window.location.href
      window.history.replaceState(null, '', '/artifacts')
      document.cookie = 'agnes_ident=original; path=/'
      let finish = (_response: Response) => {}
      const response = new Promise<Response>((resolve) => {
        finish = resolve
      })
      const early = json({ data: [artifact('early', 'Early artifact', 'final')], total: 1 })
      early.headers.set('X-Agnes-Ident', 'original')
      window.__agnesArtifactsFirstPage = {
        url: 'http://localhost/api/artifacts?view=all&include_trashed=false&limit=50&offset=0&sort=updated',
        identity: 'original',
        response,
      }
      try {
        if (state === 'ready') finish(early)
        mount()
        if (state !== 'ready') {
          await waitFor(() => expect(window.__agnesArtifactsFirstPage).toBeUndefined())
          if (state === 'changed identity') document.cookie = 'agnes_ident=changed; path=/'
          finish(state === 'failed' ? json({ detail: 'unavailable' }, 503) : early)
        }
        if (state === 'ready' || state === 'pending') {
          expect(await screen.findByText('Early artifact')).toBeInTheDocument()
          expect(listRequests()).toHaveLength(0)
        } else {
          expect(await screen.findByText('Rough notes')).toBeInTheDocument()
          expect(listRequests()).toHaveLength(1)
        }
      } finally {
        delete window.__agnesArtifactsFirstPage
        document.cookie = 'agnes_ident=; Max-Age=0; path=/'
        window.history.replaceState(null, '', originalUrl)
      }
    },
  )

  it('the All link from Home uses the first page Home prepared', async () => {
    document.cookie = 'agnes_ident=original; path=/'
    try {
      const { router, queryClient, api } = mount({}, '/artifacts?watching=true')
      await waitFor(() => expect(activeView()).toHaveTextContent('Watching'))
      handlers.set('GET /api/artifacts', (request) => {
        const response = json({ data: [artifact('early', 'Early artifact', 'final')], total: 1 })
        response.headers.set('X-Agnes-Ident', 'original')
        return new URL(request.url).searchParams.get('watching') ? listHandler()(request) : response
      })
      await prepareArtifactsFirstPage(queryClient, api, 'original', false)
      const before = listRequests().length
      await router.navigate({ to: '/artifacts', search: { view: 'all' } as never })
      expect(await screen.findByText('Early artifact')).toBeInTheDocument()
      expect(listRequests()).toHaveLength(before)
    } finally {
      document.cookie = 'agnes_ident=; Max-Age=0; path=/'
    }
  })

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

  it('opens on All as one list, sorted by last edited, with a status only where it says something', async () => {
    mount()
    await screen.findByText('Rough notes')
    expect(activeView()).toHaveTextContent(/^All(?! on)/)
    const query = listRequests().find((p) => p.get('view') === 'all' && p.get('limit') === '50')
    expect(query?.get('sort')).toBe('updated')
    expect(query?.get('status')).toBeNull()
    expect(within(rowOf('Quarterly review')).getByText('Final')).toBeInTheDocument()
    expect(within(rowOf('Rough notes')).queryByText('Draft')).not.toBeInTheDocument()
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
    await user.click(
      screen.getByRole('button', {
        name: 'Edit filter — Owner: You, Grace Hopper',
      }),
    )
    expect(await screen.findByRole('checkbox', { name: /^You/ })).toBeChecked()
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: 'Clear Agent filter' }))
    await waitFor(() => expect(history.location.search).not.toContain('agent='))
    expect(await screen.findByText('Rough notes')).toBeInTheDocument()
  }, 20_000)

  it('restores the view and filters from the URL, including old live=1 and status links', async () => {
    const { history } = mount({}, '/artifacts?view=mine&agent=Research%20agent&live=1')
    await screen.findByText('Pricing sketch')
    expect(activeView()).toHaveTextContent('Mine')
    expect(screen.getByRole('link', { name: /^Mine/ })).toHaveAttribute('aria-current', 'page')
    expect(screen.queryByText('Rough notes')).not.toBeInTheDocument()
    expect(
      screen.getByRole('button', {
        name: 'Edit filter — Agent: Research agent',
      }),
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
    await user.click(
      await screen.findByRole('button', {
        name: 'Remove “Owner: Nobody” — shows 3',
      }),
    )
    await waitFor(() => expect(history.location.search).not.toContain('owner='))
    expect(history.location.search).toContain('topic=pricing')
  })

  it('a public tag on a row filters the list by it only where the web editor is on', async () => {
    const user = userEvent.setup()
    const { history } = mount(
      { 'GET /api/artifacts/working-copies': () => json({ data: [], next_cursor: null }) },
      '/artifacts',
      false,
      true,
      true,
    )
    const chips = await screen.findAllByRole('button', { name: 'Filter by tag pricing' })
    await user.click(chips[0] as HTMLElement)
    await waitFor(() => expect(history.location.search).toContain('topic=pricing'))
    const active = await screen.findAllByRole('button', { name: 'Remove tag filter pricing' })
    await user.click(active[0] as HTMLElement)
    await waitFor(() => expect(history.location.search).not.toContain('topic='))
  })

  it('a public tag on a row is plain text where the web editor is off', async () => {
    mount()
    await screen.findAllByText('pricing')
    expect(screen.queryByRole('button', { name: 'Filter by tag pricing' })).not.toBeInTheDocument()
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
    const search = await screen.findByRole('searchbox', {
      name: 'Search artifacts',
    })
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

  it('lists a new Sheet whose import report was dismissed without a reload', async () => {
    const user = userEvent.setup()
    let created = false
    mount(
      {
        'GET /api/artifacts': (req) =>
          listHandler(created ? [...ROWS, artifact('sh1', 'Budget', 'draft')] : ROWS)(req),
        'POST /api/artifacts/sheets': () => {
          created = true
          return json(
            {
              artifact: { ...artifact('sh1', 'Budget', 'draft'), content_kind: 'sheet' },
              import_report: { dropped: ['charts'], error_cell_count: 0, error_cells: [] },
            },
            201,
          )
        },
      },
      '/artifacts',
      false,
      true,
      false,
      false,
      true,
    )
    await screen.findByRole('searchbox', { name: 'Search artifacts' })
    expect(screen.queryByText('Budget')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'New' }))
    await user.click(await screen.findByRole('menuitem', { name: 'New sheet' }))
    await user.type(await screen.findByLabelText('Title'), 'Budget')
    await user.click(screen.getByRole('button', { name: 'Create sheet' }))
    const report = await screen.findByRole('dialog', { name: /Sheet created/ })
    await user.click(within(report).getByRole('button', { name: /close/i }))
    expect(await screen.findByText('Budget')).toBeInTheDocument()
  }, 20_000)

  it('Shared with me keeps what was sent to you or your groups', async () => {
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
    expect(activeView()).toHaveTextContent('Shared with me')
    expect(listRequests().some((p) => p.get('view') === 'shared' && p.get('limit') === '50')).toBe(
      true,
    )
  })

  it('the sidebar moves between places under the same page title', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    const title = screen.getByRole('heading', { level: 1 }).textContent
    await user.click(screen.getAllByRole('link', { name: /^Watching/ })[0] as HTMLElement)
    await waitFor(() => expect(history.location.search).toContain('watching=true'))
    expect(activeView()).toHaveTextContent('Watching')
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe(title)
  })

  it('opens on the place you used last, and All stays All once you pick it', async () => {
    const user = userEvent.setup()
    window.localStorage.setItem('agnes.artifacts-filters.place.u-me', 'mine')
    const { history } = mount()
    await waitFor(() => expect(history.location.search).toContain('view=mine'))
    expect(activeView()).toHaveTextContent('Mine')
    expect(listRequests().some((p) => p.get('view') === 'all')).toBe(false)
    const views = screen.getByRole('navigation', { name: 'Views' })
    await user.click(within(views).getByRole('link', { name: /^All(?! on)/ }))
    await waitFor(() => expect(history.location.search).toBe(''))
    expect(activeView()).toHaveTextContent(/^All(?! on)/)
    expect(window.localStorage.getItem('agnes.artifacts-filters.place.u-me')).toBe('all')
  })

  it('keeps a link that already says what to show, and never restores a place you cannot open', async () => {
    window.localStorage.setItem('agnes.artifacts-filters.place.u-me', 'mine')
    const linked = mount({}, '/artifacts?view=shared')
    await waitFor(() => expect(activeView()).toHaveTextContent('Shared with me'))
    expect(linked.history.location.search).toBe('?view=shared')
    cleanup()
    window.localStorage.setItem('agnes.artifacts-filters.place.u-me', 'instance')
    const { history } = mount()
    await screen.findByText('Rough notes')
    expect(history.location.search).toBe('')
    expect(activeView()).toHaveTextContent(/^All(?! on)/)
  })

  it('a plain Artifacts link from another view still opens the place you used last', async () => {
    const user = userEvent.setup()
    window.localStorage.setItem('agnes.artifacts-filters.place.u-me', 'mine')
    const { history, router } = mount({}, '/artifacts?watching=true')
    await waitFor(() => expect(activeView()).toHaveTextContent('Watching'))
    await router.navigate({ to: '/artifacts' })
    await waitFor(() => expect(history.location.search).toBe('?view=mine'))
    expect(window.localStorage.getItem('agnes.artifacts-filters.place.u-me')).toBe('mine')
    const views = screen.getByRole('navigation', { name: 'Views' })
    const all = within(views).getByRole('link', { name: /^All(?! on)/ })
    expect(all.getAttribute('href')).toBe('/artifacts?view=all')
    await user.click(all)
    await waitFor(() => expect(activeView()).toHaveTextContent(/^All(?! on)/))
    await router.navigate({ to: '/artifacts', search: { watching: true } })
    await router.navigate({ to: '/artifacts' })
    await waitFor(() => expect(activeView()).toHaveTextContent(/^All(?! on)/))
    expect(history.location.search).toBe('')
  })

  it('an All link opens All, and a create-only visit leaves your place alone', async () => {
    window.localStorage.setItem('agnes.artifacts-filters.place.u-me', 'mine')
    const linked = mount({}, '/artifacts?view=all')
    await screen.findByText('Rough notes')
    expect(activeView()).toHaveTextContent(/^All(?! on)/)
    expect(linked.history.location.search).toBe('?view=all')
    cleanup()
    window.localStorage.setItem('agnes.artifacts-filters.place.u-me', 'mine')
    const { history } = mount({}, '/artifacts?new=1')
    await waitFor(() => expect(history.location.search).toBe('?view=mine'))
    expect(window.localStorage.getItem('agnes.artifacts-filters.place.u-me')).toBe('mine')
  })

  it('Back returns to the previous place', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    await user.click(screen.getAllByRole('link', { name: /^Watching/ })[0] as HTMLElement)
    await waitFor(() => expect(history.location.search).toContain('watching=true'))
    history.back()
    await waitFor(() => expect(history.location.search).toBe(''))
    expect(activeView()).toHaveTextContent(/^All(?! on)/)
    const views = screen.getByRole('navigation', { name: 'Views' })
    await user.click(within(views).getByRole('link', { name: /^Mine/ }))
    await waitFor(() => expect(history.location.search).toBe('?view=mine'))
    expect(window.localStorage.getItem('agnes.artifacts-filters.place.u-me')).toBe('mine')
    history.back()
    await waitFor(() => expect(history.location.search).toBe(''))
    expect(activeView()).toHaveTextContent(/^All(?! on)/)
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
    await user.click(screen.getAllByRole('link', { name: /^Systems/ })[0] as HTMLElement)
    await waitFor(() => expect(history.location.search).toContain('view=systems'))
    await user.click(await screen.findByRole('link', { name: 'Executive Report' }))
    await waitFor(() =>
      expect(decodeURIComponent(history.location.search)).toContain('sel=design:exec-report'),
    )
    const details = await screen.findByRole('complementary', {
      name: 'Design system',
    })
    expect(within(details).getByText(/Agnes design system exec-report/)).toBeInTheDocument()
    expect(within(details).getByText('Source Serif 4')).toBeInTheDocument()
    for (const link of within(details).getAllByRole('link', {
      name: /Open style guide/,
    }))
      expect(link).toHaveAttribute('href', 'https://artifacts.example.com/ds/exec-report')
    await user.click(within(details).getByRole('button', { name: 'Close details' }))
    await waitFor(() => expect(history.location.search).not.toContain('sel='))
    await user.click(screen.getByRole('button', { name: 'New' }))
    await user.click(await screen.findByRole('menuitem', { name: 'New design system' }))
    expect(await screen.findByText(/agnes design-system create/)).toBeInTheDocument()
    await user.type(await screen.findByLabelText('Name'), 'Board pack')
    expect(screen.getByLabelText('Short name for links')).toHaveValue('board-pack')
    await user.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() =>
      expect(created).toEqual([{ slug: 'board-pack', name: 'Board pack', description: null }]),
    )
  })

  it('keeps the tag of the place you are in visible on each row', async () => {
    mount(
      {
        'GET /api/artifacts': listHandler([
          artifact('g1', 'Board pack', 'draft', {
            my_tags: ['alpha', 'beta', 'board'],
          }),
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
        json(
          {
            detail: {
              error: 'no_default_channel',
              message: 'No default channel',
            },
          },
          409,
        ),
      'POST /api/artifacts/w2/watches': () =>
        json(
          {
            detail: {
              error: 'no_default_channel',
              message: 'No default channel',
            },
          },
          409,
        ),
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
          capabilities: {
            edit: true,
            share: true,
            ask_agnes: false,
            public_links: true,
          },
        }),
        artifact('e2', 'Mine two', 'draft', {
          capabilities: {
            edit: true,
            share: true,
            ask_agnes: false,
            public_links: true,
          },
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
    expect(patched).toEqual([])
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Mark as Final' }))
    await waitFor(() => expect(patched.sort()).toEqual(['/api/artifacts/e1', '/api/artifacts/e2']))
    expect(await screen.findByText(/1 artifact left as it was/)).toBeInTheDocument()
  })

  it('Enter on a partly typed tag applies the existing tag rather than creating a new one', async () => {
    const user = userEvent.setup()
    const tagCalls: unknown[] = []
    mount({
      'GET /api/artifacts': listHandler([artifact('t2', 'Plain one', 'draft')]),
      'PUT /api/artifacts/t2/tags': async (req) => {
        tagCalls.push(await req.json())
        return json({ tags: ['to-read'] })
      },
    })
    await screen.findByText('Plain one')
    await user.click(screen.getByRole('checkbox', { name: 'Select Plain one' }))
    const bar = await screen.findByRole('region', { name: 'Selected artifacts' })
    await user.click(within(bar).getByRole('button', { name: 'Add my label…' }))
    const input = await screen.findByPlaceholderText('Find or create a label')
    await waitFor(() => expect(document.activeElement).toBe(input))
    await user.keyboard('to-r{Enter}')
    await waitFor(() => expect(tagCalls).toEqual([{ add: ['to-read'] }]))
  }, 20_000)

  it('links Details, Edit my labels and Share from the row menu to the artifact page', async () => {
    const user = userEvent.setup()
    mount(
      {
        'GET /api/artifacts': listHandler([
          artifact('d9', 'Board pack', 'draft', {
            capabilities: {
              edit: true,
              share: true,
              ask_agnes: false,
              public_links: true,
            },
          }),
        ]),
      },
      '/artifacts?q=board&sel=',
    )
    await screen.findByText('Board pack')
    await user.click(screen.getByRole('button', { name: 'Actions for Board pack' }))
    expect(screen.queryByRole('menuitem', { name: 'Show details' })).not.toBeInTheDocument()
    const details = await screen.findByRole('menuitem', {
      name: 'Open settings',
    })
    const href = details.getAttribute('href') ?? ''
    expect(href).toMatch(/^\/artifacts\/d9\?return=/)
    expect(decodeURIComponent(href)).not.toContain('sel=')
    expect(screen.getByRole('menuitem', { name: 'Edit my labels…' })).toHaveAttribute(
      'href',
      `${href}#pd-tags`,
    )
    expect(screen.getByRole('menuitem', { name: 'Share…' })).toHaveAttribute(
      'href',
      `${href}#share`,
    )
  })

  it('lists only pages, with no Kind or Where it runs filter, while apps are not merged into Artifacts', async () => {
    const user = userEvent.setup()
    mount(
      {
        'GET /api/data-apps': () =>
          json([{ id: 'planner', slug: 'planner', name: 'Shift planner' }]),
      },
      '/artifacts',
      false,
      false,
    )
    await screen.findByText('Rough notes')
    expect(screen.queryByText('Shift planner')).not.toBeInTheDocument()
    expect(requests.some((r) => new URL(r.url).pathname === '/api/data-apps')).toBe(false)
    await user.keyboard('f')
    const menu = await screen.findByRole('menu', { name: 'Filter artifacts' })
    expect(within(menu).queryByRole('button', { name: /^Kind/ })).not.toBeInTheDocument()
    expect(within(menu).queryByRole('button', { name: /^Where it runs/ })).not.toBeInTheDocument()
  })

  it('says the list could not be loaded when the apps behind it fail, and retries them', async () => {
    let calls = 0
    mount({
      'GET /api/data-apps': () => {
        calls += 1
        return calls === 1
          ? json({ detail: 'down' }, 503)
          : json([{ id: 'planner', slug: 'planner', name: 'Shift planner', my_role: 'owner' }])
      },
    })
    expect(await screen.findByText(/The artifact list could not be loaded\./)).toBeInTheDocument()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('Shift planner')).toBeInTheDocument()
  })

  it('filters apps by hosting and by running state, and lets an app manager share from the row', async () => {
    const user = userEvent.setup()
    const dataApp = (slug: string, name: string, over = {}) => ({
      id: slug,
      slug,
      name,
      effective_description: '',
      owner_user_id: 'u-me',
      owner_email: 'ada@example.com',
      kind: 'hosted',
      state: 'running',
      state_label: 'running',
      url: `https://apps.example.com/${slug}/`,
      reachable: true,
      my_role: 'owner',
      can_edit: true,
      sent_to_me: false,
      visibility: 'private',
      updated_at: '2026-10-02T10:00:00Z',
      ...over,
    })
    const { history } = mount({
      'GET /api/data-apps': () =>
        json([
          dataApp('planner', 'Shift planner'),
          dataApp('napper', 'Night report', {
            state: 'sleeping',
            state_label: 'sleeping',
          }),
          dataApp('crm', 'CRM board', {
            kind: 'linked',
            state: 'linked',
            my_role: 'viewer',
            can_edit: false,
          }),
        ]),
    })
    await screen.findByText('Shift planner')
    await user.keyboard('f')
    const menu = await screen.findByRole('menu', { name: 'Filter artifacts' })
    await user.click(within(menu).getByRole('button', { name: /^Where it runs/ }))
    await user.click(within(menu).getByRole('checkbox', { name: /^External/ }))
    await user.click(within(menu).getByRole('button', { name: 'Done' }))
    await waitFor(() => expect(history.location.search).toContain('hosting=Linked'))
    expect(screen.getByText('CRM board')).toBeInTheDocument()
    expect(screen.queryByText('Shift planner')).not.toBeInTheDocument()
    expect(screen.queryByText('Rough notes')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Clear Where it runs filter' }))
    await user.keyboard('f')
    const again = await screen.findByRole('menu', { name: 'Filter artifacts' })
    await user.click(within(again).getByRole('button', { name: /^Status/ }))
    await user.click(within(again).getByRole('checkbox', { name: /^Sleeping/ }))
    await user.click(within(again).getByRole('button', { name: 'Done' }))
    await waitFor(() => expect(history.location.search).toContain('state=Sleeping'))
    expect(screen.getByText('Night report')).toBeInTheDocument()
    expect(screen.queryByText('Shift planner')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Actions for Night report' }))
    expect(await screen.findByRole('menuitem', { name: 'Share…' })).toBeInTheDocument()
  }, 20_000)

  it('sends an old ?sel= link for an artifact to its page', async () => {
    const replace = vi.fn()
    vi.stubGlobal('location', { ...window.location, replace })
    mount({}, '/artifacts?q=board&sel=f1')
    await waitFor(() =>
      expect(replace).toHaveBeenCalledWith(
        `/artifacts/f1?return=${encodeURIComponent('/artifacts?q=board')}`,
      ),
    )
    vi.unstubAllGlobals()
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
    expect(within(bar).getByRole('button', { name: 'Add my label…' })).toBeEnabled()
  })

  it('starts as a grid on every tab and remembers a switch to the list everywhere', async () => {
    window.localStorage.removeItem('agnes.artifacts-filters.layout')
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByRole('link', { name: /^Rough notes/ })
    expect(document.querySelectorAll('.index-card').length).toBeGreaterThan(0)
    await user.click(screen.getByRole('button', { name: /^Display/ }))
    await user.click(await screen.findByRole('radio', { name: 'List' }))
    await waitFor(() => expect(document.querySelectorAll('.index-card')).toHaveLength(0))
    expect(window.localStorage.getItem('agnes.artifacts-filters.layout')).toBe('list')
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('button', { name: 'Save as view' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: /^Mine/ }))
    await waitFor(() => expect(history.location.search).toContain('view=mine'))
    expect(document.querySelectorAll('.index-card')).toHaveLength(0)
  })

  describe('with the artifact viewer on', () => {
    it('opens Settings and Share from the row menu without leaving the list', async () => {
      const user = userEvent.setup()
      mount(
        {
          'GET /api/artifacts': listHandler([
            artifact('d9', 'Board pack', 'draft', {
              capabilities: {
                edit: true,
                share: true,
                ask_agnes: false,
                public_links: true,
              },
            }),
          ]),
        },
        '/artifacts?q=board&sel=',
        false,
        true,
        false,
        true,
      )
      await screen.findByText('Board pack')
      await user.click(screen.getByRole('button', { name: 'Actions for Board pack' }))
      const details = await screen.findByRole('menuitem', {
        name: 'Settings…',
      })
      const href = (details.getAttribute('href') ?? '').replace(/#pd-sheet$/, '')
      expect(details).toHaveAttribute('href', `${href}#pd-sheet`)
      expect(href).toMatch(/^\/artifacts\/d9\?return=/)
      expect(screen.getByRole('menuitem', { name: 'Share…' })).not.toHaveAttribute('href')
    })

    it('opens a quick look with Space on a focused artifact and steps with the arrow keys', async () => {
      const user = userEvent.setup()
      mount(
        {
          'GET /api/artifacts': listHandler([
            artifact('q1', 'First look', 'draft', { head_version: 1 }),
            artifact('q2', 'Second look', 'final', { head_version: 2 }),
          ]),
          'POST /api/artifacts/q1/embed-codes': async () => json({ codes: { '1': 'c1' } }),
          'POST /api/artifacts/q2/embed-codes': async () => json({ codes: { '2': 'c2' } }),
        },
        '/artifacts',
        false,
        true,
        false,
        true,
      )
      const title = await screen.findByRole('link', { name: /^First look/ })
      title.focus()
      await user.keyboard(' ')
      const dialog = await screen.findByRole('dialog', { name: 'First look' })
      expect(within(dialog).getByText('1 of 2')).toBeInTheDocument()
      await waitFor(() =>
        expect(dialog.querySelector('iframe')?.getAttribute('src')).toBe(
          'https://artifacts.example.com/p/q1/v/1/embed?c=c1',
        ),
      )
      await user.keyboard('{ArrowRight}')
      expect(await screen.findByRole('dialog', { name: 'Second look' })).toBeInTheDocument()
      expect(screen.getByRole('link', { name: 'Open page' }).getAttribute('href')).toMatch(
        /^\/artifacts\/q2\?return=/,
      )
      await user.keyboard('{Escape}')
      await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    })

    it('opens the artifact page in the same tab from a click on its grid card', async () => {
      lookNext()
      window.localStorage.setItem('agnes.artifacts-filters.layout', 'grid')
      const assign = vi.fn()
      vi.stubGlobal('location', { ...window.location, assign })
      const user = userEvent.setup()
      mount({}, '/artifacts', false, true, false, true)
      const title = await screen.findByRole('link', { name: /^Rough notes/ })
      expect(title.getAttribute('href')).toMatch(/^\/artifacts\/d1\?return=/)
      expect(title).not.toHaveAttribute('target')
      await user.click(
        title.closest('.index-card')!.querySelector<HTMLElement>('.artifact-card__meta')!,
      )
      expect(assign).toHaveBeenCalledWith(expect.stringMatching(/^\/artifacts\/d1\?return=/))
      vi.unstubAllGlobals()
    })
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
    await screen.findByRole('link', { name: /^Rough notes/ })
    await waitFor(() =>
      expect(document.querySelectorAll('[data-preview] iframe').length).toBeGreaterThan(0),
    )
    const frame = document.querySelector<HTMLIFrameElement>('[data-preview] iframe')!
    expect(frame.getAttribute('src')).toMatch(
      /^https:\/\/artifacts\.example\.com\/p\/[^/]+\/v\/1\/embed\?c=one-time&inert=1&scheme=(light|dark)$/,
    )
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts')
    expect(frame.tabIndex).toBe(-1)
    expect(minted).toEqual(['/api/artifacts/g1/embed-codes'])
    expect(document.querySelectorAll('[data-preview="unavailable"]')).toHaveLength(1)
  })

  it('shows created, opens and access as icon and value on every grid card once turned on in Display', async () => {
    lookNext()
    window.localStorage.setItem('agnes.artifacts-filters.layout', 'grid')
    window.localStorage.setItem(
      'agnes.artifacts-filters.display',
      JSON.stringify({
        group: 'none',
        hidden: [],
        cardShown: ['access'],
        shown: ['created', 'opens'],
      }),
    )
    const rows = [
      artifact('d1', 'Rough notes', 'draft', {
        created_at: '2026-10-01T10:00:00Z',
        opens_total: 12,
        opens_unique: 4,
      }),
      artifact('f1', 'Quarterly review', 'final', {
        created_at: '2026-10-02T10:00:00Z',
        access_label: 'only_owner',
      }),
    ]
    mount({ 'GET /api/artifacts': listHandler(rows) })
    await screen.findByRole('link', { name: /^Rough notes/ })
    const card = (title: string) =>
      screen
        .getByRole('link', { name: new RegExp(`^${title}`) })
        .closest('.artifact-card') as HTMLElement
    expect(within(card('Rough notes')).getByTitle(/^Created /)).toHaveTextContent(
      /Created Oct 1, 2026/,
    )
    expect(within(card('Rough notes')).getByTitle(/12 opens in total/)).toHaveTextContent(
      '12 opens',
    )
    expect(within(card('Rough notes')).getByText('Everyone')).toBeInTheDocument()
    expect(within(card('Rough notes')).queryByText('Draft')).toBeNull()
    expect(within(card('Quarterly review')).getByText('Final')).toBeInTheDocument()
    expect(within(card('Quarterly review')).queryByTitle(/opens in total/)).toBeNull()
    expect(within(card('Quarterly review')).getByText('Private')).toBeInTheDocument()
  })

  it('lists spaces first as folders that open in the viewer, with Quick look only on artifacts', async () => {
    lookNext()
    window.localStorage.setItem('agnes.artifacts-filters.layout', 'grid')
    const rows = [
      artifact('d1', 'Rough notes', 'final', {
        head_version: 1,
        spaces: [{ id: 's1', title: 'Board packs' }],
      }),
      artifact('s1', 'Board packs', 'final', {
        is_space: true,
        head_version: 1,
        space_member_count: 2,
        space_preview: ['Rough notes', 'Pricing sketch'],
      }),
    ]
    mount(
      { 'GET /api/artifacts': listHandler(rows) },
      '/artifacts',
      false,
      true,
      false,
      true,
      false,
      { space_reader_enabled: true, static_previews: true },
    )
    const links = await screen.findAllByRole('link', { name: /^Board packs$/ })
    expect(links.some((link) => link.closest('[data-card-title]'))).toBe(true)
    expect(links.some((link) => !link.closest('[data-card-title]'))).toBe(true)
    const titles = Array.from(document.querySelectorAll('[data-card-title]')).map(
      (el) => el.textContent,
    )
    expect(titles[0]).toContain('Board packs')
    expect(screen.getByText('2 artifacts')).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: /Quick look.*Board packs/ }),
    ).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Quick look.*Rough notes/ })).toBeInTheDocument()
    expect(links.every((link) => link.getAttribute('href')?.startsWith('/artifacts/s1'))).toBe(true)
  })

  it('shows public tags on grid cards by default with the web editor on, and remembers hiding them', async () => {
    lookNext()
    window.localStorage.setItem('agnes.artifacts-filters.layout', 'grid')
    const user = userEvent.setup()
    mount({}, '/artifacts', false, true, true)
    await screen.findByRole('link', { name: /^Rough notes/ })
    const tagButtons = () => screen.queryAllByRole('button', { name: 'Filter by tag pricing' })
    expect(
      (await screen.findAllByRole('button', { name: 'Filter by tag pricing' })).length,
    ).toBeGreaterThan(0)
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: /^Display/ }))
    const box = await screen.findByRole('checkbox', { name: 'Tags' })
    expect(box).toBeChecked()
    await user.click(box)
    await user.keyboard('{Escape}')
    await waitFor(() => expect(tagButtons()).toHaveLength(0))
    cleanup()
    mount({}, '/artifacts', false, true, true)
    await screen.findByRole('link', { name: /^Rough notes/ })
    expect(tagButtons()).toHaveLength(0)
  })

  it('keeps public tags off grid cards until chosen when the web editor is off', async () => {
    lookNext()
    window.localStorage.setItem('agnes.artifacts-filters.layout', 'grid')
    const user = userEvent.setup()
    mount()
    await screen.findByRole('link', { name: /^Rough notes/ })
    await user.click(screen.getByRole('button', { name: /^Display/ }))
    expect(await screen.findByRole('checkbox', { name: 'Tags' })).not.toBeChecked()
    expect(screen.queryAllByText('pricing')).toHaveLength(0)
  })

  it('keeps a tags choice made before the default when another card field is toggled', async () => {
    lookNext()
    window.localStorage.setItem('agnes.artifacts-filters.layout', 'grid')
    window.localStorage.setItem(
      'agnes.artifacts-filters.display',
      JSON.stringify({
        group: 'none',
        hidden: ['created', 'opens'],
        shown: [],
        cardShown: ['topics'],
      }),
    )
    const user = userEvent.setup()
    mount({}, '/artifacts', false, true, true)
    await screen.findByRole('link', { name: /^Rough notes/ })
    await user.click(screen.getByRole('button', { name: /^Display/ }))
    await user.click(await screen.findByRole('checkbox', { name: 'Marks' }))
    cleanup()
    mount()
    await screen.findByRole('link', { name: /^Rough notes/ })
    expect((await screen.findAllByText('pricing')).length).toBeGreaterThan(0)
  })

  it('leaves Summary out of the grid Display options because the card sheet shows it', async () => {
    lookNext()
    window.localStorage.setItem('agnes.artifacts-filters.layout', 'grid')
    const user = userEvent.setup()
    mount()
    await screen.findByRole('link', { name: /^Rough notes/ })
    await user.click(screen.getByRole('button', { name: /^Display/ }))
    await screen.findByRole('checkbox', { name: 'Marks' })
    expect(screen.queryByRole('checkbox', { name: 'Summary' })).toBeNull()
  })

  describe('editing from the overview', () => {
    const EDITABLE = artifact('d9', 'Board pack', 'draft', {
      capabilities: { edit: true, share: true, ask_agnes: false, public_links: true },
      head_version: 2,
    })
    const mountEditable = (webEditor: boolean, rows = [EDITABLE]) => {
      const assign = vi.fn()
      vi.stubGlobal('location', { ...window.location, assign })
      const user = userEvent.setup()
      mount(
        {
          'GET /api/artifacts': listHandler(rows),
          'GET /api/artifacts/working-copies': () => json({ data: [], next_cursor: null }),
        },
        '/artifacts',
        false,
        true,
        webEditor,
      )
      return { assign, user }
    }

    it('shows Edit in the row menu only for an editable draft with the web editor on, and opens the editor', async () => {
      const { assign, user } = mountEditable(true)
      await screen.findByText('Board pack')
      await user.click(screen.getByRole('button', { name: 'Actions for Board pack' }))
      await user.click(await screen.findByRole('menuitem', { name: 'Edit' }))
      await waitFor(() =>
        expect(assign.mock.calls.at(-1)?.[0]).toMatch(/^\/artifacts\/d9\?return=.*&edit=1$/),
      )
    })

    it('offers no Edit with the web editor off, on a final artifact or without edit rights', async () => {
      const off = mountEditable(false)
      await screen.findByText('Board pack')
      await off.user.click(screen.getByRole('button', { name: 'Actions for Board pack' }))
      await screen.findByRole('menuitem', { name: 'Open settings' })
      expect(screen.queryByRole('menuitem', { name: 'Edit' })).not.toBeInTheDocument()
      cleanup()
      const on = mountEditable(true, [ROWS[0] as typeof EDITABLE, ROWS[2] as typeof EDITABLE])
      await screen.findByText('Rough notes')
      await on.user.click(screen.getByRole('button', { name: 'Actions for Rough notes' }))
      await screen.findByRole('menuitem', { name: 'Open details' })
      expect(screen.queryByRole('menuitem', { name: 'Edit' })).not.toBeInTheDocument()
      await on.user.keyboard('{Escape}')
      await on.user.click(screen.getByRole('button', { name: 'Actions for Quarterly review' }))
      await screen.findByRole('menuitem', { name: 'Open settings' })
      expect(screen.queryByRole('menuitem', { name: 'Edit' })).not.toBeInTheDocument()
    })

    it('offers no Edit for a draft that has no version yet', async () => {
      const { user } = mountEditable(true, [{ ...EDITABLE, head_version: null } as typeof EDITABLE])
      await screen.findByText('Board pack')
      await user.click(screen.getByRole('button', { name: 'Actions for Board pack' }))
      await screen.findByRole('menuitem', { name: 'Open settings' })
      expect(screen.queryByRole('menuitem', { name: 'Edit' })).not.toBeInTheDocument()
    })

    it('Shift+click opens the editor and Alt+click opens the settings', async () => {
      const { assign, user } = mountEditable(true)
      const title = await screen.findByRole('link', { name: /^Board pack/ })
      await user.keyboard('{Shift>}')
      await user.click(title)
      await user.keyboard('{/Shift}')
      await waitFor(() =>
        expect(assign.mock.calls.at(-1)?.[0]).toMatch(/^\/artifacts\/d9\?return=.*&edit=1$/),
      )
      await user.keyboard('{Alt>}')
      await user.click(title)
      await user.keyboard('{/Alt}')
      expect(assign.mock.calls.at(-1)?.[0]).toMatch(/^\/artifacts\/d9\?return=/)
    })

    it('leaves modifier clicks alone with the web editor off', async () => {
      const { assign, user } = mountEditable(false)
      const title = await screen.findByRole('link', { name: /^Board pack/ })
      await user.keyboard('{Alt>}')
      await user.click(title)
      await user.keyboard('{/Alt}')
      expect(assign).not.toHaveBeenCalled()
    })
  })

  it('opens the artifact from a click anywhere on its grid card, and toggles the selection instead while selecting', async () => {
    lookNext()
    window.localStorage.setItem('agnes.artifacts-filters.layout', 'grid')
    const open = vi.spyOn(window, 'open').mockReturnValue(null)
    const user = userEvent.setup()
    const { history } = mount()
    const title = await screen.findByRole('link', { name: /^Rough notes/ })
    const meta = () =>
      title.closest('.index-card')!.querySelector<HTMLElement>('.artifact-card__meta')!
    await user.click(meta())
    expect(open).toHaveBeenCalledWith(
      'https://artifacts.example.com/p/d1',
      '_blank',
      'noopener,noreferrer',
    )
    const checkbox = screen.getByRole('checkbox', {
      name: 'Select Rough notes',
    })
    await user.click(checkbox)
    expect(await screen.findByRole('region', { name: 'Selected artifacts' })).toBeInTheDocument()
    await user.click(meta())
    expect(checkbox).not.toBeChecked()
    await user.click(screen.getByRole('checkbox', { name: 'Select Pricing sketch' }))
    await user.click(title)
    expect(checkbox).toBeChecked()
    expect(open).toHaveBeenCalledTimes(1)
    expect(history.location.search).not.toContain('sel=')
    open.mockRestore()
  })

  it('lists design systems, then document types, then writing styles on the Systems tab', async () => {
    lookNext()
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
    await user.click(screen.getByRole('button', { name: 'More artifact places' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Systems' }))
    await waitFor(() => expect(history.location.search).toContain('view=systems'))
    const report = await screen.findByRole('link', { name: 'Data report' })
    expect(
      screen
        .getByText('Document types')
        .compareDocumentPosition(screen.getByText('Writing styles')),
    ).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
    expect(screen.getByRole('button', { name: 'Filter' })).toBeDisabled()
    await user.click(report)
    await waitFor(() =>
      expect(decodeURIComponent(history.location.search)).toContain('sel=content:data-report'),
    )
    const details = await screen.findByRole('complementary', {
      name: 'Document type',
    })
    expect(within(details).getByText('A report built on numbers.')).toBeInTheDocument()
    expect(await within(details).findByText('Proposing a system change.')).toBeInTheDocument()
    await user.click(within(details).getByRole('button', { name: 'Use in new artifact' }))
    const dialog = await screen.findByRole('dialog', { name: 'New artifact' })
    expect(
      await within(dialog).findByRole('combobox', { name: 'Document type' }),
    ).toHaveTextContent('Data report')
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('button', { name: 'Add examples' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'New' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Add content system' }))
    expect(await screen.findByRole('dialog', { name: 'Add content system' })).toBeInTheDocument()
  }, 20_000)

  it('an old content systems link opens the Systems tab and lists every content system, past one page', async () => {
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

  it.each(['next', 'classic'])(
    'an admin imports the worked examples from the Systems tab on the %s look',
    async (look) => {
      if (look === 'next') lookNext()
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
      await user.click(
        await screen.findByRole('button', { name: look === 'next' ? 'New' : 'Add examples' }),
      )
      await user.click(await screen.findByRole('menuitem', { name: /^Add worked examples/ }))
      await waitFor(() => expect(imports).toBe(1))
    },
  )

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
      screen.getByRole('button', { name: /Edit filter — My labels, all of: board, q3/ }),
    ).toBeInTheDocument()
    await waitFor(() => expect(listRequests().at(-1)?.get('tag')).toBe('board'))
    await user.click(screen.getByRole('button', { name: /Edit filter — My labels/ }))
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
    await user.click(within(menu).getByRole('button', { name: /^My labels/ }))
    await user.click(await within(menu).findByRole('radio', { name: 'Any' }))
    await waitFor(() => expect(within(menu).getByRole('radio', { name: 'Any' })).toBeChecked())
    await user.click(within(menu).getByRole('checkbox', { name: /board/ }))
    await user.click(within(menu).getByRole('checkbox', { name: /q3/ }))
    expect(await screen.findByText('Q3 one')).toBeInTheDocument()
    expect(screen.getByText('Board one')).toBeInTheDocument()
    expect(listRequests().at(-1)?.get('tag')).toBeNull()
  }, 20_000)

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
    expect(activeView()).toHaveTextContent(/^All(?! on)/)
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
          capabilities: {
            edit: true,
            share: true,
            ask_agnes: false,
            public_links: true,
          },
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
    expect(patches).toEqual([])
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Mark as Final' }))
    await waitFor(() => expect(patches).toEqual([{ status: 'final' }]))
  })

  it('offers no Draft or Final filter, bulk action or row action while the instance turns them off', async () => {
    const user = userEvent.setup()
    const editable = {
      capabilities: { edit: true, share: true, ask_agnes: false, public_links: true },
    }
    mount(
      {
        'GET /api/artifacts': listHandler([
          { ...artifact('n1', 'Board pack', 'draft', editable), status: null },
          { ...artifact('n2', 'Price list', 'final', editable), status: null },
        ] as unknown as typeof ROWS),
        'GET /api/artifacts/facets': () => json({ ...FACETS, status: { trashed: 0 }, total: 2 }),
      },
      '/artifacts?status=draft',
      false,
      false,
      false,
      false,
      false,
      { status_enabled: false },
    )
    expect(await screen.findByText('Board pack')).toBeInTheDocument()
    expect(screen.getByText('Price list')).toBeInTheDocument()
    expect(screen.queryByText('Draft')).not.toBeInTheDocument()
    expect(screen.queryByText('Final')).not.toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: 'Select all shown' }))
    const bar = screen.getByRole('region', { name: 'Selected artifacts' })
    expect(within(bar).queryByRole('button', { name: 'Mark as final' })).not.toBeInTheDocument()
    expect(within(bar).queryByRole('button', { name: 'Reopen as draft' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Actions for Board pack' }))
    expect(await screen.findByRole('menuitem', { name: 'Move to trash' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Mark as final' })).not.toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Reopen as draft' })).not.toBeInTheDocument()
  })

  it('drops the Status column and its Display field while Draft/Final is off, unless app states fill it', async () => {
    const user = userEvent.setup()
    mount({}, '/artifacts', false, false, false, false, false, { status_enabled: false })
    await screen.findByText('Rough notes')
    expect(screen.queryByRole('columnheader', { name: 'Status' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /^Display/ }))
    expect(await screen.findByRole('checkbox', { name: 'Made by' })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: 'Status' })).not.toBeInTheDocument()
    cleanup()

    mount({}, '/artifacts', false, true, false, false, false, { status_enabled: false })
    await screen.findByText('Rough notes')
    expect(screen.getByRole('columnheader', { name: 'Status' })).toBeInTheDocument()
  })

  it('an empty trash says so', async () => {
    mount({ 'GET /api/artifacts': listHandler([]) }, '/artifacts?status=trashed')
    expect(await screen.findByText('Trash is empty')).toBeInTheDocument()
    expect(screen.getByText(/wait here until you restore them/)).toBeInTheDocument()
  })

  it('searches as you type, without pressing Enter', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    await user.type(screen.getByRole('searchbox', { name: 'Search artifacts' }), 'notes')
    await waitFor(() => expect(history.location.search).toContain('q=notes'), {
      timeout: 2000,
    })
  })

  it('keeps the space between words while the search applies', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByText('Rough notes')
    const box = screen.getByRole('searchbox', { name: 'Search artifacts' })
    await user.type(box, 'sales ')
    await waitFor(() => expect(history.location.search).toContain('q=sales'), {
      timeout: 2000,
    })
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
    await waitFor(() => expect(history.location.search).toBe('?view=mine'), {
      timeout: 1500,
    })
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
    expect(within(tabs).getByRole('link', { name: /^All(?! on)/ })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(within(tabs).getByRole('link', { name: 'Trash' })).toBeInTheDocument()
    expect(screen.queryByRole('complementary', { name: 'Artifacts sections' })).toBeNull()
    await user.click(within(tabs).getByRole('link', { name: /^Watching/ }))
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
    await user.click(within(tabs).getByRole('link', { name: /^Mine/ }))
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
    await user.click(
      within(card).getAllByRole('button', {
        name: 'Delete view',
      })[0] as HTMLElement,
    )
    const dialog = await screen.findByRole('dialog', {
      name: 'Delete this view?',
    })
    await waitFor(() => expect(dialog).toContainElement(document.activeElement as HTMLElement))
    await user.click(within(dialog).getByRole('button', { name: 'Delete view' }))
    await waitFor(() => expect(within(tabs).queryByRole('link', { name: /Pricing/ })).toBeNull())
    const note = await screen.findByText('Deleted the view “Pricing”')
    await user.click(
      within(note.closest('li') as HTMLElement).getByRole('button', {
        name: 'Undo',
      }),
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
      within(card).getByRole('button', { name: 'Edit filter — Tags: pricing' }),
    ).toBeInTheDocument()
    await user.type(within(form).getByRole('textbox', { name: 'View name' }), 'Pricing work')
    await user.click(within(form).getByRole('button', { name: 'Create view' }))
    const tabs = screen.getByRole('navigation', { name: 'Views' })
    const tab = await within(tabs).findByRole('link', { name: 'Pricing work' })
    expect(tab).toHaveAttribute('aria-current', 'page')
    expect(activeView()).toHaveTextContent('Pricing work')
    expect(history.location.search).toMatch(/v=v/)
    const stored = JSON.parse(
      window.localStorage.getItem('agnes.artifacts-filters.views.u-me') ?? '[]',
    ) as { name: string; search: Record<string, string> }[]
    expect(stored).toEqual([
      expect.objectContaining({
        name: 'Pricing work',
        search: { view: 'mine', topic: 'pricing' },
      }),
    ])
    expect(screen.queryByRole('button', { name: 'Save view' })).not.toBeInTheDocument()
    await user.click(within(tabs).getByRole('button', { name: 'New view' }))
    const second = screen.getByRole('region', { name: 'New view' })
    await user.type(within(second).getByRole('textbox', { name: 'View name' }), 'pricing WORK')
    expect(within(second).getByRole('alert')).toHaveTextContent('You already have a view called')
    expect(within(second).getByRole('button', { name: 'Create view' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    await user.click(within(second).getByRole('button', { name: 'Cancel' }))
    await user.click(screen.getByRole('button', { name: 'Clear Tags filter' }))
    expect(await screen.findByRole('button', { name: 'Save view' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Reset' }))
    await waitFor(() => expect(history.location.search).toContain('topic=pricing'))
    await user.click(within(tabs).getByRole('link', { name: /^All(?! on)/ }))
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
