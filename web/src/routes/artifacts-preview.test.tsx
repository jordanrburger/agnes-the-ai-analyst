import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../api/client'
import type { Bootstrap } from '../bootstrap'
import { artifactsPreviewApi } from '../features/artifacts-preview/api'
import { accessCopy } from '../features/artifacts-preview/format'
import { Inspector, modelFromRow } from '../features/artifacts-preview/Inspector'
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
    const handler = handlers.get(`${req.method} ${new URL(req.url).pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${req.url}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

function artifact(id: string, title: string, status: 'final' | 'draft', extra = {}) {
  return {
    id,
    title,
    status,
    head_summary: `${title} summary`,
    head_topics: [],
    head_keywords: [],
    owner_user_id: 'u-other',
    owner_name: 'Grace Hopper',
    access_label: 'selected',
    open_comments: 0,
    my_tags: [],
    updated_at: '2026-10-03T10:00:00Z',
    url: `https://artifacts.example.com/p/${id}`,
    ...extra,
  }
}

const FACETS = {
  status: { draft: 2, final: 1, trashed: 0 },
  topics: [
    { topic: 'security', count: 2 },
    { topic: 'pricing', count: 1 },
  ],
  owners: [{ user_id: 'u-other', name: 'Grace Hopper', count: 3 }],
  agents: [{ agent_id: 'ag-1', name: 'Research agent', count: 1 }],
  made_by_my_agents: 0,
  my_labels: [],
  total: 3,
}

const FINAL_ROWS = [artifact('f1', 'Quarterly review', 'final')]
const DRAFT_ROWS = [
  artifact('d1', 'Rough notes', 'draft'),
  artifact('d2', 'Pricing sketch', 'draft'),
]

function listHandler(finals = FINAL_ROWS, drafts = DRAFT_ROWS): Handler {
  return (req) => {
    const status = new URL(req.url).searchParams.get('status')
    const data = status === 'final' ? finals : status === 'draft' ? drafts : []
    return json({ data, total: data.length, limit: 25, offset: 0, view: 'all' })
  }
}

function mount(
  overrides: Record<string, Handler> = {},
  url = '/artifacts-preview',
  facets: Record<string, unknown> = FACETS,
  isAdmin = false,
) {
  handlers.set('GET /api/artifacts', listHandler())
  handlers.set('GET /api/artifacts/facets', () => json(facets))
  handlers.set('GET /api/ui-previews/artifacts-list', () =>
    json({ key: 'artifacts-list', enabled: true, my_feedback: null }),
  )
  handlers.set('POST /api/ui-previews/artifacts-list/visit', () =>
    json({ key: 'artifacts-list', enabled: true, my_feedback: null }),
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
    route: '/artifacts-preview',
    routes: [{ path: '/artifacts-preview', spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [url] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

function mockWidth(width: number) {
  class FakeResizeObserver {
    constructor(private readonly callback: (entries: unknown[]) => void) {}
    observe(target: Element) {
      this.callback([{ contentRect: { width }, target }])
    }
    unobserve() {}
    disconnect() {}
  }
  vi.stubGlobal('ResizeObserver', FakeResizeObserver)
}

function pane(name: string) {
  return document.querySelector(`[data-pane="${name}"]`)
}

function facetRequests() {
  return requests.filter(
    (r) => r.method === 'GET' && new URL(r.url).pathname === '/api/artifacts/facets',
  )
}

function listRequests(status: string) {
  return requests.filter((r) => {
    const url = new URL(r.url)
    return (
      r.method === 'GET' &&
      url.pathname === '/api/artifacts' &&
      url.searchParams.get('status') === status
    )
  })
}

describe('ArtifactsPreviewPage', () => {
  it('final section loads separately and renders before drafts', async () => {
    mount()
    const finalTitle = await screen.findByText('Quarterly review')
    const draftTitle = await screen.findByText('Rough notes')
    expect(
      finalTitle.compareDocumentPosition(draftTitle) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
    expect(listRequests('final')[0]?.url).toContain('limit=5')
    expect(listRequests('draft')[0]?.url).toContain('limit=25')
    expect(new URL(listRequests('final')[0]!.url).searchParams.get('include_trashed')).toBe('false')
    expect(screen.getByRole('heading', { name: /^Final/ })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: /^Drafts/ })).toBeInTheDocument()
  })

  it('drops the owner and access columns on a narrow screen', async () => {
    mockWidth(600)
    mount()
    await screen.findByText('Rough notes')
    expect(screen.getByRole('combobox', { name: 'Collection' })).toBeInTheDocument()
    expect(screen.queryByText('Grace Hopper')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Copy link to/ })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Rough notes' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('button', { name: 'Watch' })).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Copy link' })).toBeInTheDocument()
    expect(pane('sidebar')).toBeNull()
  })

  it('shortens the note and folds Feedback and the explainer into More on a narrow page', async () => {
    mockWidth(600)
    mount()
    await screen.findByText('Rough notes')
    expect(screen.getByRole('link', { name: 'Back to current' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Back to the current page' })).toBeNull()
    expect(screen.getByRole('button', { name: 'New artifact' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Feedback' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'What artifacts are for' })).toBeNull()
    const header = screen.getByRole('heading', { level: 1 }).parentElement!.parentElement!
      .parentElement!
    expect(header.contains(screen.getByRole('searchbox', { name: 'Search artifacts' }))).toBe(true)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'More' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Feedback' }))
    expect(await screen.findByText('How is the new Artifacts page?')).toBeInTheDocument()
  })

  it('opens the explainer from More on a narrow page', async () => {
    mockWidth(600)
    mount()
    await screen.findByText('Rough notes')
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'More' }))
    await user.click(await screen.findByRole('menuitem', { name: 'What artifacts are for' }))
    expect(await screen.findByText('Meeting prep that becomes the deck')).toBeInTheDocument()
  })

  it('shows three panes on a wide page once something is selected', async () => {
    mockWidth(1300)
    mount()
    await screen.findByText('Rough notes')
    expect(pane('sidebar')).not.toBeNull()
    expect(pane('list')).not.toBeNull()
    expect(pane('inspector')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Rough notes' }))
    await screen.findByRole('complementary', { name: 'Artifact details' })
    expect(pane('inspector')).not.toBeNull()
  })

  it('spans the header over the list and the inline inspector and pins the inspector', async () => {
    mockWidth(1300)
    mount()
    await screen.findByText('Rough notes')
    fireEvent.click(screen.getByRole('button', { name: 'Rough notes' }))
    await screen.findByRole('complementary', { name: 'Artifact details' })
    const header = screen.getByRole('heading', { level: 1 }).parentElement!.parentElement!
    expect(header.contains(screen.getByRole('searchbox', { name: 'Search artifacts' }))).toBe(true)
    expect(header.contains(pane('list'))).toBe(false)
    expect(header.nextElementSibling?.contains(pane('list'))).toBe(true)
    expect(header.nextElementSibling?.contains(pane('inspector'))).toBe(true)
    const pinned = pane('inspector')!.firstElementChild as HTMLElement
    expect(pinned.style.position).toBe('sticky')
    expect(pinned.style.top).toBe('0px')
    expect(pinned.style.maxHeight).toBe('100vh')
  })

  it('shows My work and Shared with me counts from the everything facets', async () => {
    mockWidth(1300)
    mount({}, '/artifacts-preview', {
      ...FACETS,
      owners: [
        { user_id: 'u-me', name: 'Ada', count: 1 },
        { user_id: 'u-other', name: 'Grace Hopper', count: 2 },
      ],
    })
    await screen.findByText('Rough notes')
    const nav = screen.getByRole('navigation', { name: 'Artifact collections' })
    const mine = within(nav).getByRole('button', { name: /^My work/ })
    const shared = within(nav).getByRole('button', { name: /^Shared with me/ })
    await waitFor(() => expect(mine).toHaveTextContent('My work1'))
    expect(shared).toHaveTextContent('Shared with me2')
    expect(within(nav).getByRole('button', { name: /^Watching/ })).toHaveTextContent(/^Watching$/)
    expect(facetRequests()).toHaveLength(1)
  })

  it('keeps the inspector out of the layout on a medium page', async () => {
    mockWidth(900)
    mount()
    await screen.findByText('Rough notes')
    expect(pane('sidebar')).not.toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Rough notes' }))
    await screen.findByRole('dialog')
    expect(pane('inspector')).toBeNull()
  })

  it('records the visit once on load with a POST, never on the GET', async () => {
    mount()
    await screen.findByText('Quarterly review')
    const visits = requests.filter(
      (r) => new URL(r.url).pathname === '/api/ui-previews/artifacts-list/visit',
    )
    expect(visits).toHaveLength(1)
    expect(visits[0]!.method).toBe('POST')
  })

  it('row shows at most two topic chips', async () => {
    mount({
      'GET /api/artifacts': listHandler([
        artifact('f1', 'Quarterly review', 'final', {
          head_topics: ['security', 'sandbox', 'csp'],
        }),
      ]),
    })
    const row = (await screen.findByText('Quarterly review')).closest('li')!
    expect(
      within(row).getByRole('button', { name: 'Filter by topic security' }),
    ).toBeInTheDocument()
    expect(within(row).getByRole('button', { name: 'Filter by topic sandbox' })).toBeInTheDocument()
    expect(within(row).queryByRole('button', { name: 'Filter by topic csp' })).toBeNull()
  })

  it.each([
    ['only_owner', false, 'Only owner'],
    ['only_owner', true, 'Only me'],
    ['selected', false, 'Selected people'],
    ['everyone', false, 'Everyone'],
    ['public', false, 'Public link'],
  ] as const)('access label copy %s mine=%s', (label, mine, copy) => {
    expect(accessCopy(label, mine)).toBe(copy)
  })

  it('shows the public link in a row', async () => {
    mount({
      'GET /api/artifacts': listHandler([
        artifact('f1', 'Quarterly review', 'final', { access_label: 'public' }),
      ]),
    })
    const row = (await screen.findByText('Quarterly review')).closest('li')!
    expect(within(row).getAllByText('Public link').length).toBeGreaterThan(0)
  })

  it('topic suggestion adds a token and sets keyword', async () => {
    mount()
    await screen.findByText('Quarterly review')
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search artifacts' }), {
      target: { value: 'sec' },
    })
    fireEvent.click(await screen.findByRole('option', { name: '#security' }))
    expect(
      await screen.findByRole('button', { name: 'Remove topic filter #security' }),
    ).toBeInTheDocument()
    await waitFor(() =>
      expect(requests.some((r) => new URL(r.url).searchParams.get('keyword') === 'security')).toBe(
        true,
      ),
    )
  })

  it('made by my agents hidden at zero', async () => {
    mount()
    await screen.findByText('Quarterly review')
    expect(screen.queryByRole('button', { name: /Made by my agents/ })).toBeNull()
  })

  it('made by my agents shown when there are some', async () => {
    mount({}, '/artifacts-preview', { ...FACETS, made_by_my_agents: 3 })
    expect(await screen.findByRole('button', { name: /Made by my agents/ })).toBeInTheDocument()
  })

  it('hides My labels without any and lists them otherwise', async () => {
    mount({}, '/artifacts-preview', { ...FACETS, my_labels: [{ tag: 'to-read', count: 2 }] })
    expect(await screen.findByRole('button', { name: /to-read/ })).toBeInTheDocument()
    expect(screen.getByText('My labels')).toBeInTheDocument()
  })

  it('inspector uses the loaded row and edits labels', async () => {
    let body: unknown = null
    handlers.set('PUT /api/artifacts/f1/tags', async (req) => {
      body = await req.json()
      return json({ artifact_id: 'f1', tags: ['to-read'] })
    })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Quarterly review' }))
    const input = await screen.findByRole('textbox', { name: 'New label' })
    fireEvent.change(input, { target: { value: 'to-read' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add label' }))
    await waitFor(() => expect(body).toEqual({ add: ['to-read'] }))
    expect(requests.some((r) => new URL(r.url).pathname === '/api/artifacts/f1')).toBe(false)
  })

  it('deep link outside the loaded rows opens the full row model', async () => {
    let query: URLSearchParams | null = null
    mount(
      {
        'GET /api/artifacts': (req) => {
          const params = new URL(req.url).searchParams
          if (params.get('id') === 'x9') {
            query = params
            return json({
              data: [
                artifact('x9', 'Deep linked', 'draft', {
                  owner_user_id: 'u-me',
                  created_by_agent_name: 'Research agent',
                  opens_total: 7,
                  open_comments: 2,
                  my_tags: ['to-read'],
                }),
              ],
              total: 1,
              limit: 1,
              offset: 0,
              view: 'all',
            })
          }
          return listHandler()(req)
        },
      },
      '/artifacts-preview?sel=x9',
    )
    expect(await screen.findByText('Research agent')).toBeInTheDocument()
    expect(screen.getByText('Comments')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Remove label to-read' })).toBeInTheDocument()
    expect(query!.get('include_trashed')).toBe('true')
    expect(query!.get('limit')).toBe('1')
  })

  it('watch subscribes to versions and comments', async () => {
    let body: unknown = null
    handlers.set('POST /api/artifacts/f1/watches', async (req) => {
      body = await req.json()
      return json({ id: 'w1' })
    })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Watch Quarterly review' }))
    await waitFor(() => expect(body).toEqual({ events: ['version', 'comment'] }))
  })

  it('points a first-time watcher at channel setup instead of a bare error', async () => {
    handlers.set('POST /api/artifacts/f1/watches', () =>
      json({ detail: { error: 'no_default_channel', message: 'no default' } }, 409),
    )
    mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Watch Quarterly review' }))
    const link = await screen.findByRole('link', { name: 'Set up a watch channel' })
    expect(link).toHaveAttribute('href', '/me/artifact-watches')
  })

  it('shows channel setup inside the open inspector when Watch there fails', async () => {
    handlers.set('POST /api/artifacts/f1/watches', () =>
      json({ detail: { error: 'no_default_channel', message: 'no default' } }, 409),
    )
    mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Quarterly review' }))
    const dialog = await screen.findByRole('complementary', { name: 'Artifact details' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Watch' }))
    expect(
      await within(dialog).findByRole('link', { name: 'Set up a watch channel' }),
    ).toHaveAttribute('href', '/me/artifact-watches')
  })

  it('feedback popover sends vote and comment', async () => {
    let body: unknown = null
    handlers.set('PUT /api/ui-previews/artifacts-list/feedback', async (req) => {
      body = await req.json()
      return json({ preview_key: 'artifacts-list', user_id: 'u-me', visit_days: 1, vote: 1 })
    })
    mount()
    await screen.findByText('Quarterly review')
    fireEvent.click(screen.getByRole('button', { name: 'Feedback' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Thumbs up' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'Comment' }), {
      target: { value: 'Much better' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    await waitFor(() => expect(body).toEqual({ vote: 1, comment: 'Much better' }))
    expect(await screen.findByText('Thanks, saved.')).toBeInTheDocument()
  })

  it('prefills feedback from the saved vote', async () => {
    mount({
      'GET /api/ui-previews/artifacts-list': () =>
        json({
          key: 'artifacts-list',
          enabled: true,
          my_feedback: { vote: -1, comment: 'Too busy' },
        }),
    })
    await screen.findByText('Quarterly review')
    fireEvent.click(screen.getByRole('button', { name: 'Feedback' }))
    await waitFor(() =>
      expect(screen.getByRole('textbox', { name: 'Comment' })).toHaveValue('Too busy'),
    )
    expect(screen.getByRole('button', { name: 'Thumbs down' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })

  it('hides the Final section entirely when it has no rows', async () => {
    mount({ 'GET /api/artifacts': listHandler([], DRAFT_ROWS) })
    expect(await screen.findByText('Rough notes')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: /^Final/ })).toBeNull()
    expect(screen.getByRole('heading', { name: /^Drafts/ })).toBeInTheDocument()
  })

  it('empty final tab shows view drafts', async () => {
    mount({ 'GET /api/artifacts': listHandler([], DRAFT_ROWS) }, '/artifacts-preview?status=final')
    expect(await screen.findByText('No final documents yet.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'View drafts' }))
    await waitFor(() => expect(screen.queryByText('No final documents yet.')).toBeNull())
    expect(await screen.findByText('Rough notes')).toBeInTheDocument()
  })

  it('offers to show all final documents beyond the first five', async () => {
    mount({
      'GET /api/artifacts': (req) => {
        const status = new URL(req.url).searchParams.get('status')
        const data = status === 'final' ? FINAL_ROWS : status === 'draft' ? DRAFT_ROWS : []
        const total = status === 'final' ? 7 : data.length
        return json({ data, total, limit: 25, offset: 0, view: 'all' })
      },
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Show all 7 final →' }))
    await waitFor(() =>
      expect(listRequests('final').some((r) => r.url.includes('limit=25'))).toBe(true),
    )
  })

  it('shows skeleton rows while the list loads', async () => {
    mount({ 'GET /api/artifacts': () => new Promise<Response>(() => {}) })
    expect(await screen.findByLabelText('Loading artifacts')).toBeInTheDocument()
    expect(screen.queryByText('Quarterly review')).toBeNull()
  })

  it('carries sort and live data in the URL, the requests and the facets', async () => {
    mount({}, '/artifacts-preview?sort=title&live=true')
    await screen.findByText('Quarterly review')
    for (const status of ['final', 'draft']) {
      const params = new URL(listRequests(status)[0]!.url).searchParams
      expect(params.get('sort')).toBe('title')
      expect(params.get('has_live_data')).toBe('true')
    }
    expect(
      facetRequests().some((r) => new URL(r.url).searchParams.get('has_live_data') === 'true'),
    ).toBe(true)
    expect(screen.getByRole('switch', { name: 'Live data' })).toBeChecked()
  })

  it('keeps Last edited as an explicit sort while searching', async () => {
    mount({}, '/artifacts-preview?q=budget')
    await waitFor(() => expect(listRequests('final').length).toBeGreaterThan(0))
    expect(new URL(listRequests('final')[0]!.url).searchParams.get('sort')).toBe('relevance')
    fireEvent.keyDown(screen.getByLabelText('Sort by'), { key: 'Enter' })
    const options = Array.from(document.querySelectorAll('[role=option]'))
    fireEvent.click(options.find((o) => o.textContent === 'Last edited')!)
    await waitFor(() =>
      expect(
        listRequests('final').some((r) => new URL(r.url).searchParams.get('sort') === 'updated'),
      ).toBe(true),
    )
    expect(screen.getByLabelText('Sort by')).toHaveTextContent('Last edited')
  })

  it('the live data switch refetches with has_live_data', async () => {
    mount()
    await screen.findByText('Quarterly review')
    expect(new URL(listRequests('final')[0]!.url).searchParams.has('has_live_data')).toBe(false)
    fireEvent.click(screen.getByRole('switch', { name: 'Live data' }))
    await waitFor(() =>
      expect(
        listRequests('final').some(
          (r) => new URL(r.url).searchParams.get('has_live_data') === 'true',
        ),
      ).toBe(true),
    )
  })

  it('lists All on instance for admins only', async () => {
    mount()
    await screen.findByText('Quarterly review')
    expect(screen.queryByRole('button', { name: /All on instance/ })).toBeNull()
    cleanup()
    mount({}, '/artifacts-preview', FACETS, true)
    expect(await screen.findByRole('button', { name: /All on instance/ })).toBeInTheDocument()
  })

  it('the instance view asks the API for view=instance', async () => {
    mount({}, '/artifacts-preview?view=instance', FACETS, true)
    await screen.findByText('Quarterly review')
    expect(new URL(listRequests('final')[0]!.url).searchParams.get('view')).toBe('instance')
  })

  it('arrow keys move the selection and Escape closes the inspector', async () => {
    mount()
    await screen.findByText('Quarterly review')
    fireEvent.keyDown(document.body, { key: 'ArrowDown' })
    const dialog = await screen.findByRole('complementary', { name: 'Artifact details' })
    expect(within(dialog).getAllByText('Quarterly review').length).toBeGreaterThan(0)
    fireEvent.keyDown(document.body, { key: 'ArrowDown' })
    await waitFor(() =>
      expect(
        within(screen.getByRole('complementary', { name: 'Artifact details' })).getAllByText(
          'Rough notes',
        ).length,
      ).toBeGreaterThan(0),
    )
    fireEvent.keyDown(document.body, { key: 'ArrowUp' })
    await waitFor(() =>
      expect(
        within(screen.getByRole('complementary', { name: 'Artifact details' })).getAllByText(
          'Quarterly review',
        ).length,
      ).toBeGreaterThan(0),
    )
    fireEvent.keyDown(document.body, { key: 'Escape' })
    await waitFor(() =>
      expect(screen.queryByRole('complementary', { name: 'Artifact details' })).toBeNull(),
    )
  })

  it('ignores arrow keys while focus is on a control outside the list', async () => {
    const editable = artifact('f1', 'Quarterly review', 'final', {
      owner_user_id: 'u-me',
      capabilities: { edit: true, share: true, ask_agnes: true },
      chat_enabled: false,
    })
    mount({ 'GET /api/artifacts': listHandler([editable]) }, '/artifacts-preview?sel=f1')
    const toggle = await screen.findByLabelText('Ask Agnes')
    const selected = () => document.querySelector('[data-pane="list"] li[aria-current="true"]')
    expect(selected()).toHaveTextContent('Quarterly review')
    toggle.focus()
    fireEvent.keyDown(toggle, { key: 'ArrowDown' })
    fireEvent.keyDown(toggle, { key: 'ArrowUp' })
    const sidebarControl = document.querySelector('[data-pane="sidebar"] button') as HTMLElement
    fireEvent.keyDown(sidebarControl, { key: 'ArrowDown' })
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(selected()).toHaveTextContent('Quarterly review')
    fireEvent.keyDown(document.body, { key: 'ArrowDown' })
    await waitFor(() => expect(selected()).toHaveTextContent('Rough notes'))
  })

  it('the slash key focuses the search field', async () => {
    mount()
    await screen.findByText('Quarterly review')
    fireEvent.keyDown(document.body, { key: '/' })
    expect(screen.getByRole('searchbox', { name: 'Search artifacts' })).toHaveFocus()
  })

  it('explains what artifacts are for with a way to try it', async () => {
    mount()
    await screen.findByText('Quarterly review')
    fireEvent.click(screen.getByRole('button', { name: 'What artifacts are for' }))
    expect(await screen.findByText('Meeting prep that becomes the deck')).toBeInTheDocument()
    const links = screen.getAllByRole('link', { name: /^Try it/ })
    expect(links).toHaveLength(6)
    expect(links[0]).toHaveAttribute('href', '/artifacts?new=1')
  })

  it('shows the empty-instance state with a way to publish', async () => {
    mount({ 'GET /api/artifacts': listHandler([], []) }, '/artifacts-preview?status=draft', {
      ...FACETS,
      status: { draft: 0, final: 0, trashed: 0 },
      topics: [],
      total: 0,
    })
    expect(await screen.findByText('No artifacts yet. Publish your first one.')).toBeInTheDocument()
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign })
    const buttons = screen.getAllByRole('button', { name: 'New artifact' })
    expect(buttons).toHaveLength(2)
    for (const button of buttons) fireEvent.click(button)
    expect(assign).toHaveBeenCalledTimes(2)
    expect(assign).toHaveBeenCalledWith('/artifacts?new=1')
    vi.unstubAllGlobals()
  })

  it('shows nothing-found for a search with a clear action', async () => {
    mount({ 'GET /api/artifacts': listHandler([], []) }, '/artifacts-preview?q=zzz&status=draft')
    expect(await screen.findByText('Nothing matched “zzz” in All I can see.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Clear filters' })).toBeInTheDocument()
  })

  it('back link carries the current filters', async () => {
    mount({}, '/artifacts-preview?q=roadmap&view=mine&status=final')
    const link = await screen.findByRole('link', { name: 'Back to the current page' })
    expect(link).toHaveAttribute('href', '/artifacts?q=roadmap&view=mine&status=final')
  })

  it('a legacy status=trashed link opens the trash view and links back to it', async () => {
    mount({}, '/artifacts-preview?status=trashed&q=old')
    await waitFor(() => expect(listRequests('trashed').length).toBeGreaterThan(0))
    const link = await screen.findByRole('link', { name: 'Back to the current page' })
    expect(link).toHaveAttribute('href', '/artifacts?q=old&status=trashed')
  })

  it('trash lists trashed artifacts only', async () => {
    mount({}, '/artifacts-preview?view=trash')
    await waitFor(() => expect(listRequests('trashed').length).toBeGreaterThan(0))
    expect(listRequests('final')).toHaveLength(0)
    expect(listRequests('draft')).toHaveLength(0)
    expect(screen.queryByRole('radio', { name: /Final/ })).toBeNull()
  })

  it('renders a search snippet with highlighted words and no raw markup', async () => {
    mount({
      'GET /api/artifacts': listHandler([
        artifact('f1', 'Quarterly review', 'final', {
          search_snippet: 'a &lt;b&gt; <mark>pricing</mark> model',
        }),
      ]),
    })
    const mark = await screen.findByText('pricing', { selector: 'mark' })
    expect(mark.tagName).toBe('MARK')
    expect(screen.getByText(/a <b>/)).toBeInTheDocument()
  })

  it('the All collection fetches facets once', async () => {
    mount()
    await screen.findByText('Quarterly review')
    await waitFor(() => expect(facetRequests().length).toBeGreaterThan(0))
    expect(facetRequests()).toHaveLength(1)
  })

  it('a narrower collection fetches its own scope plus the everything scope only', async () => {
    mount({}, '/artifacts-preview?view=mine')
    await waitFor(() => expect(facetRequests().length).toBeGreaterThan(0))
    await screen.findByText('Quarterly review')
    expect(facetRequests()).toHaveLength(2)
  })

  it('the trash facet requests only trashed artifacts', async () => {
    mount({}, '/artifacts-preview?view=trash')
    await waitFor(() => expect(facetRequests().length).toBeGreaterThan(0))
    for (const r of facetRequests()) {
      const params = new URL(r.url).searchParams
      if (params.get('include_trashed') === 'true') expect(params.get('status')).toBe('trashed')
    }
  })

  it('inspector topics are every topic the server lists', () => {
    const row = artifact('f1', 'Quarterly review', 'final', {
      head_topics: ['raw keyword', 'second'],
      all_topics: ['raw keyword', 'second', 'third'],
    })
    expect(modelFromRow(row as never, null).topics).toEqual(['raw keyword', 'second', 'third'])
    expect(modelFromRow(artifact('f2', 'Other', 'final') as never, null).topics).toEqual([])
  })
})

const EDITOR = { edit: true, share: true, ask_agnes: true }

function renderInspector(
  extra: Record<string, unknown> = {},
  props: Partial<Parameters<typeof Inspector>[0]> = {},
) {
  const row = artifact('f1', 'Quarterly review', 'draft', {
    owner_user_id: 'u-me',
    capabilities: EDITOR,
    chat_enabled: false,
    readership_enabled: false,
    comments_open: true,
    comments_visible: true,
    head_version: 12,
    review_url: 'https://artifacts.example.com/p/f1/review',
    versions_url: 'https://artifacts.example.com/p/f1/versions',
    data_mode: 'none',
    ...extra,
  })
  const onClose = vi.fn()
  const onChanged = vi.fn()
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = artifactsPreviewApi(createApiClient('csrf-test', 'http://localhost'))
  render(
    <QueryClientProvider client={queryClient}>
      <Inspector
        id="f1"
        row={row as never}
        api={api}
        currentUserId="u-me"
        presentation="inline"
        onClose={onClose}
        onWatch={vi.fn()}
        onCopyLink={vi.fn()}
        onChanged={onChanged}
        {...props}
      />
    </QueryClientProvider>,
  )
  return { onClose, onChanged }
}

describe('Inspector', () => {
  it('renders inline as a plain pane without a dialog or backdrop', () => {
    renderInspector()
    expect(screen.getByRole('complementary', { name: 'Artifact details' })).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.queryByRole('figure', { name: 'Summary preview' })).toBeNull()
    expect(screen.getAllByText('Quarterly review')).toHaveLength(1)
  })

  it('keeps the comment switches behind a collapsed disclosure', async () => {
    const user = userEvent.setup()
    renderInspector()
    const toggle = screen.getByRole('button', { name: 'Comment settings' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('switch', { name: 'Anyone who can open it may comment' })).toBeNull()
    await user.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('switch', { name: 'Anyone who can open it may comment' })).toBeChecked()
    expect(
      screen.getByRole('switch', { name: 'Comments visible to everyone who can open it' }),
    ).toBeChecked()
    await user.click(toggle)
    expect(screen.queryByRole('switch', { name: 'Anyone who can open it may comment' })).toBeNull()
  })

  it('groups the facts into two sets', () => {
    renderInspector({ created_by_agent_name: 'Scout', data_mode: 'viewer' })
    const groups = Array.from(
      document.querySelectorAll('dl[aria-label="Details"] > div'),
    ) as HTMLElement[]
    expect(groups).toHaveLength(2)
    const labels = (el: HTMLElement) =>
      Array.from(el.querySelectorAll('dt')).map((d) => d.textContent)
    expect(labels(groups[0]!)).toEqual(['Status', 'Owner', 'Made by', 'Access'])
    expect(labels(groups[1]!)).toEqual(['Ask Agnes', 'Readers', 'Comments', 'Version', 'Live data'])
  })

  it('renders the sheet presentation as a dialog', async () => {
    renderInspector({}, { presentation: 'sheet' })
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
  })

  it('marks a draft as final and reopens a final one', async () => {
    let body: unknown = null
    handlers.set('PATCH /api/artifacts/f1', async (req) => {
      body = await req.json()
      return json({ id: 'f1' })
    })
    const { onChanged } = renderInspector()
    fireEvent.click(screen.getByRole('button', { name: 'Mark as final' }))
    await waitFor(() => expect(body).toEqual({ status: 'final' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
    expect(await screen.findByRole('button', { name: 'Reopen as draft' })).toBeInTheDocument()
  })

  it('shows an inline error and reverts when a change fails', async () => {
    handlers.set('PATCH /api/artifacts/f1', () => json({ detail: 'nope' }, 409))
    const { onChanged } = renderInspector({ chat_enabled: false })
    fireEvent.click(screen.getByRole('switch', { name: 'Ask Agnes' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('nope')
    expect(screen.getByRole('switch', { name: 'Ask Agnes' })).not.toBeChecked()
    expect(onChanged).not.toHaveBeenCalled()
  })

  it('hides the Ask Agnes switch when the instance does not allow it', () => {
    renderInspector({ capabilities: { ...EDITOR, ask_agnes: false } })
    expect(screen.queryByRole('switch', { name: 'Ask Agnes' })).toBeNull()
    expect(screen.getByText('Not available on this instance')).toBeInTheDocument()
  })

  it('turns Ask Agnes on through a PATCH', async () => {
    let body: unknown = null
    handlers.set('PATCH /api/artifacts/f1', async (req) => {
      body = await req.json()
      return json({ id: 'f1' })
    })
    renderInspector()
    fireEvent.click(screen.getByRole('switch', { name: 'Ask Agnes' }))
    await waitFor(() => expect(body).toEqual({ chat_enabled: true }))
  })

  it('tells not tracked apart from zero opens', () => {
    renderInspector({ readership_enabled: false, opens_total: null })
    expect(screen.getByText('Not tracked')).toBeInTheDocument()
  })

  it('shows zero opens when tracking is on', () => {
    renderInspector({ readership_enabled: true, opens_total: 0, opens_unique: 0 })
    expect(screen.getByText('0 opens · 0 people')).toBeInTheDocument()
  })

  it('offers no switches to someone who cannot edit', () => {
    renderInspector({ capabilities: { edit: false, share: false, ask_agnes: true } })
    expect(screen.queryAllByRole('switch')).toHaveLength(0)
    expect(screen.queryByRole('button', { name: 'Mark as final' })).toBeNull()
    expect(screen.queryByRole('link', { name: 'Change sharing…' })).toBeNull()
  })

  it('links sharing and data settings to the detail page', () => {
    renderInspector({ data_mode: 'viewer', access_label: 'public' })
    expect(screen.getByRole('link', { name: 'Change sharing…' })).toHaveAttribute(
      'href',
      '/artifacts/f1#pd-access-panel',
    )
    expect(screen.getByRole('link', { name: 'Data settings →' })).toHaveAttribute(
      'href',
      '/artifacts/f1#pd-data',
    )
    expect(screen.getByRole('link', { name: 'Review →' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'History →' })).toBeInTheDocument()
  })

  it('lists every topic of the row', () => {
    renderInspector({ all_topics: ['security', 'pricing', 'q4 plan', 'x'] })
    const topics = within(screen.getByRole('region', { name: 'Topics' }))
      .getAllByRole('listitem')
      .map((li) => li.textContent)
    expect(topics).toEqual(['#security', '#pricing', '#q4 plan', '#x'])
  })

  it('moves to trash from the overflow menu', async () => {
    let trashed = 0
    handlers.set('DELETE /api/artifacts/f1', () => {
      trashed += 1
      return new Response(null, { status: 204 })
    })
    const user = userEvent.setup()
    const { onChanged } = renderInspector()
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Move to trash' }))
    await waitFor(() => expect(trashed).toBe(1))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
  })

  it('restores a trashed artifact from the overflow menu', async () => {
    let restored = 0
    handlers.set('POST /api/artifacts/f1/restore', () => {
      restored += 1
      return json({ id: 'f1' })
    })
    const user = userEvent.setup()
    renderInspector({ status: 'trashed' })
    expect(screen.queryByRole('button', { name: 'Mark as final' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Restore' }))
    await waitFor(() => expect(restored).toBe(1))
  })

  it('offers no settings switches on a trashed artifact but keeps Restore', async () => {
    const user = userEvent.setup()
    renderInspector({ status: 'trashed', chat_enabled: true, readership_enabled: true })
    expect(screen.queryAllByRole('switch')).toHaveLength(0)
    expect(screen.queryByRole('button', { name: 'Comment settings' })).toBeNull()
    expect(screen.getByText('On')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    expect(await screen.findByRole('menuitem', { name: 'Restore' })).toBeInTheDocument()
  })

  it('offers no trash action to someone who cannot edit', async () => {
    const user = userEvent.setup()
    renderInspector({ capabilities: { edit: false, share: false, ask_agnes: false } })
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    expect(await screen.findByRole('menuitem', { name: 'Details page' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Move to trash' })).toBeNull()
  })

  it('closes on Escape', () => {
    const { onClose } = renderInspector()
    fireEvent.keyDown(screen.getByRole('button', { name: 'Copy link' }), { key: 'Escape' })
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('shows channel setup inside the inspector when needed', () => {
    renderInspector({}, { needsChannel: true })
    expect(screen.getByRole('link', { name: 'Set up a watch channel' })).toHaveAttribute(
      'href',
      '/me/artifact-watches',
    )
  })
})
