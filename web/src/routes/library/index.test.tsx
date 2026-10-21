import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { page, SECTION } from '../../features/library/fixtures'
import type { RowPage } from '../../features/library/types'
import { createAppRouter } from '../../router'

const calls: { method: string; path: string }[] = []
let pageStatus = 200
let sections: (() => unknown[]) | null = null
let membershipStatus = 200
let inStack = false

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const access = (member: boolean) => ({
  member,
  actions: {
    add: { available: !member, reason: null, label: 'Add to my agents' },
    remove: { available: member, reason: null, label: 'Remove' },
  },
})

const row = (id: string, name: string, kind: string, overrides: Partial<RowPage> = {}) => ({
  key: `${kind}:${id}`,
  kind,
  id,
  backing: {},
  name,
  description: '',
  owner: {},
  sharing: {},
  access: access(overrides.stack_state === 'in_stack'),
  detail_path: `/library/${id}`,
  connection: null,
  page: page(overrides),
})

const section = (key: string, tab: string, label: string, kind: string, rows: unknown[]) => ({
  ...SECTION,
  key,
  tab,
  label,
  kind,
  count: rows.length,
  rows,
})

const folder = row('col1', 'Customer interviews', 'files', {
  is_folder: true,
  slug: 'customer-interviews',
  file_count: 1,
  file_id: '',
  stack_state: '',
})
const looseFile = row('doc1', 'Org chart', 'files')
const plugin = () =>
  row('p1', 'Weekly digest', 'plugin', {
    type_key: 'plugin',
    tab: 'capabilities',
    stack_state: inStack ? 'in_stack' : 'available',
    file_id: '',
    share_type: null,
  })

const fullSections = () => [
  section('files', 'knowledge', 'Files', 'library', [folder, looseFile]),
  section('plugin', 'capabilities', 'Plugins', 'plugin', [plugin()]),
]

const response = () => ({
  tabs: [],
  counts: { in_stack: inStack ? 1 : 0 },
  sections: (sections ?? fullSections)(),
  definitions: null,
  load_errors: [],
  grantable_exists: false,
  connected: true,
  show_unverified_trust: false,
  entity_facets: [],
  add_menu: {
    source: false,
    tools: false,
    package: false,
    apps: false,
    build: false,
    upload: true,
    agent: false,
  },
  narrowed: false,
  lede: 'Everything your agents can draw on.',
  folder_peek: 10,
  is_admin: false,
  user_id: '1',
})

beforeEach(() => {
  calls.length = 0
  pageStatus = 200
  membershipStatus = 200
  inStack = false
  sections = null
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    calls.push({ method: req.method, path: url.pathname })
    if (url.pathname === '/api/library/page')
      return pageStatus === 200 ? json(response()) : json({ detail: 'boom' }, pageStatus)
    if (url.pathname === '/api/library/folders/col1/files')
      return json({
        collection_id: 'col1',
        slug: 'customer-interviews',
        files: [{ id: 'f1', name: 'Interview notes', detail_path: '/library/f1', page: page() }],
        total: 1,
        hidden: 0,
      })
    if (url.pathname === '/api/library/plugin/p1/membership') {
      if (membershipStatus !== 200) return json({ detail: 'nope' }, membershipStatus)
      inStack = req.method === 'POST'
      return json({})
    }
    return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

function mount(path = '/library') {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'person@example.com', name: 'Pat', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/library',
    routes: [{ path: '/library', spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

describe('Library page', () => {
  it('invites an empty library to upload', async () => {
    sections = () => []
    mount()
    expect(await screen.findAllByRole('button', { name: 'Upload files' })).toHaveLength(2)
    expect(screen.queryByText('Customer interviews')).not.toBeInTheDocument()
  })

  it('opens the upload dialog from an upload link, and drops the link once it closes', async () => {
    const router = mount('/library?upload=1')
    expect(await screen.findByRole('dialog', { name: 'Upload files' })).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(router.state.location.search).not.toHaveProperty('upload'))
    expect(screen.queryByRole('dialog', { name: 'Upload files' })).not.toBeInTheDocument()
  })

  it('offers a retry when the page cannot load', async () => {
    pageStatus = 500
    mount()
    const retry = await screen.findByRole('button', { name: 'Try again' })
    pageStatus = 200
    await userEvent.click(retry)
    expect(await screen.findByRole('region', { name: 'Summary' })).toBeInTheDocument()
  })

  it('clears a search that matches nothing', async () => {
    mount('/library?q=zzzz&view=files')
    const clear = await screen.findAllByRole('button', { name: 'Clear search' })
    expect(screen.queryByText('Customer interviews')).not.toBeInTheDocument()
    await userEvent.click(clear[0]!)
    expect(await screen.findByText('Customer interviews')).toBeInTheDocument()
  })

  it('switches a row on, and puts it back when the server refuses', async () => {
    mount('/library?view=plugins')
    const toggle = () => screen.getByRole('switch', { name: 'Agents use Weekly digest' })
    await screen.findByRole('switch', { name: 'Agents use Weekly digest' })
    membershipStatus = 500
    await userEvent.click(toggle())
    await waitFor(() => expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1))
    await waitFor(() => expect(toggle()).not.toBeChecked())
    membershipStatus = 200
    await userEvent.click(toggle())
    await waitFor(() => expect(toggle()).toBeChecked())
  })

  it('loads a folder files when it is opened', async () => {
    mount('/library?view=files')
    await userEvent.click(
      await screen.findByRole('button', { name: 'Show files in Customer interviews' }),
    )
    expect(await screen.findByText('Interview notes')).toBeInTheDocument()
  })

  it('opens and closes the details panel, and switches view tabs', async () => {
    mount('/library?view=files')
    const name = await screen.findByText('Org chart')
    await userEvent.click(name.closest('tr') as HTMLElement)
    const panel = await screen.findByRole('dialog', { name: /Org chart/ })
    expect(within(panel).getByText('Org chart')).toBeInTheDocument()
    expect(within(panel).getByRole('link', { name: 'Open' })).toHaveAttribute(
      'href',
      '/library/doc1',
    )
    await userEvent.keyboard('{Escape}')
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: /Org chart/ })).not.toBeInTheDocument(),
    )
    await userEvent.click(screen.getAllByRole('link', { name: /Skills/ })[0]!)
    expect(await screen.findByText('Weekly digest')).toBeInTheDocument()
    expect(screen.queryByText('Org chart')).not.toBeInTheDocument()
  })

  it('shows one table grouped by kind, and regroups it by owner with a Kind column', async () => {
    mount('/library?view=all&group=kind')
    expect(await screen.findByRole('button', { name: /^Files/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Plugins/ })).toBeInTheDocument()
    expect(screen.getAllByRole('table')).toHaveLength(1)
    expect(screen.queryByRole('columnheader', { name: 'Kind' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Display/ }))
    await userEvent.click(await screen.findByRole('combobox', { name: /Group/ }))
    await userEvent.click(await screen.findByRole('option', { name: 'Owner' }))
    expect(await screen.findByRole('columnheader', { name: 'Kind' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^You/ })).toBeInTheDocument()
  })

  it('does not offer custom views', async () => {
    mount('/library?view=all&group=owner')
    await screen.findByRole('navigation', { name: 'Views' })
    expect(screen.queryByRole('button', { name: 'New view' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save as view' })).not.toBeInTheDocument()
  })

  it('shows a tab per kind the viewer holds, and the title stays Library', async () => {
    mount('/library?view=plugins')
    await screen.findByText('Weekly digest')
    const tabs = within(screen.getByRole('navigation', { name: 'Views' }))
    expect(tabs.getByRole('link', { name: /^Skills/ })).toBeInTheDocument()
    expect(tabs.queryByRole('link', { name: /^Plugins/ })).not.toBeInTheDocument()
    expect(tabs.getByRole('link', { name: /^Files/ })).toBeInTheDocument()
    expect(tabs.queryByRole('link', { name: /^Memory/ })).not.toBeInTheDocument()
    expect(tabs.getByRole('link', { current: 'page' })).toHaveTextContent(/^Skills/)
    const title = screen.getByRole('heading', { level: 1 }).textContent
    await userEvent.setup().click(tabs.getByRole('link', { name: /^Files/ }))
    await waitFor(() =>
      expect(tabs.getByRole('link', { current: 'page' })).toHaveTextContent(/^Files/),
    )
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe(title)
  })

  it('opens an old section link on its kind tab', async () => {
    mount('/library?section=plugin')
    expect(await screen.findByText('Weekly digest')).toBeInTheDocument()
    expect(
      within(screen.getByRole('navigation', { name: 'Views' })).getByRole('link', {
        current: 'page',
      }),
    ).toHaveTextContent(/^Skills/)
    expect(screen.queryByText('Org chart')).not.toBeInTheDocument()
  })

  it('opens an old tab link on the Library home', async () => {
    mount('/library?tab=capabilities')
    expect(await screen.findByRole('heading', { level: 1, name: /^Library/ })).toBeInTheDocument()
    expect(await screen.findByRole('region', { name: 'Summary' })).toBeInTheDocument()
  })

  it('shows the home first, and every match across kinds once you search', async () => {
    mount('/library')
    expect(await screen.findByRole('region', { name: 'Summary' })).toBeInTheDocument()
    const summary = screen.getByRole('region', { name: 'Summary' })
    expect(summary).toHaveTextContent(/Agnes has access to /)
    expect(summary).not.toHaveTextContent(/Your agents can/)
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    await userEvent.type(screen.getByRole('searchbox', { name: 'Search the library' }), 'org')
    const [results] = await screen.findAllByRole('table')
    expect(within(results!).getByText('Org chart')).toBeInTheDocument()
    expect(screen.getAllByRole('table')).toHaveLength(1)
  })

  it('keeps memory off the tabs but shows it when a memory link opens the library', async () => {
    sections = () => [
      ...fullSections(),
      section('memory_domain', 'knowledge', 'Memory', 'memory', [
        row('m1', 'Finance policies', 'memory_domain', { stack_state: 'in_stack' }),
      ]),
    ]
    mount('/library?section=memory_domain')
    expect(await screen.findByText('Finance policies')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /^Memory/ })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('link', { name: /^Overview/ }))
    expect(await screen.findByRole('region', { name: 'Summary' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /^Memory/ })).not.toBeInTheDocument()
  })

  it('keeps focus in the search box when typing on the home switches to results', async () => {
    mount('/library')
    const box = await screen.findByRole('searchbox', { name: 'Search the library' })
    await userEvent.type(box, 'org')
    expect(await screen.findByText('Org chart')).toBeInTheDocument()
    await waitFor(() =>
      expect(document.activeElement).toHaveAttribute('aria-label', 'Search the library'),
    )
  })

  it('arrives on a section and highlights a new row', async () => {
    const scroll = vi.spyOn(Element.prototype, 'scrollIntoView')
    mount('/library?section=plugin&new=p1')
    await screen.findByText('Weekly digest')
    await waitFor(() =>
      expect(
        scroll.mock.contexts.some((el) => (el as Element).textContent?.includes('Weekly digest')),
      ).toBe(true),
    )
  })
})
