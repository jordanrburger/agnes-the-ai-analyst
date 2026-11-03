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
let sections: unknown[] = []
let knowledgeMap = true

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
  detail_path: kind === 'data_package' ? `/catalog/p/${id}` : `/library/${id}`,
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

const response = () => ({
  tabs: [],
  counts: { in_stack: 0 },
  sections: sections,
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
  knowledge_map: knowledgeMap,
})

const files = Array.from({ length: 7 }, (_, i) => row(`f${i}`, `Report ${i}`, 'files'))

beforeEach(() => {
  calls.length = 0
  knowledgeMap = true
  sections = [
    section('files', 'knowledge', 'Files', 'library', files),
    section('data_package', 'knowledge', 'Data packages', 'data', [
      row('pkg', 'Revenue', 'data_package', { file_id: '' }),
    ]),
  ]
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    calls.push({ method: req.method, path: url.pathname })
    if (url.pathname === '/api/library/page') return json(response())
    if (url.pathname === '/api/data-packages/pkg/detail')
      return json({
        tables: [{ id: 'orders', name: 'orders', display_name: 'Orders', rows: 1200 }],
      })
    if (url.pathname === '/api/graph/search')
      return json({
        subjects: [{ id: 'c1', type: 'client', attrs: { name: 'Pinecrest Care' }, claim_count: 2 }],
      })
    return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

function mount(path: string, knowledge: boolean) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'person@example.com', name: 'Pat', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: new URL(path, 'http://localhost').pathname,
    routes: [
      { path: '/library', spa: true },
      { path: '/knowledge', spa: true },
    ],
    switches: { plugins_destination: true, agents_inbox_next: false, knowledge },
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

describe('Library polish behind the knowledge switch', () => {
  it('caps each kind at five rows on All and sends See all to that tab', async () => {
    const router = mount('/library', true)
    await screen.findByText('Report 0')
    expect(screen.getByText('Report 4')).toBeInTheDocument()
    expect(screen.queryByText('Report 5')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'See all 7 Files' }))
    expect(await screen.findByText('Report 6')).toBeInTheDocument()
    expect(router.state.location.search).toMatchObject({ view: 'files' })
    expect(screen.queryByRole('button', { name: /See all/ })).not.toBeInTheDocument()
  })

  it('leaves the All list uncapped with the switch off', async () => {
    mount('/library', false)
    expect(await screen.findByText('Report 6')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /See all/ })).not.toBeInTheDocument()
  })

  it('leaves the map to the Knowledge home and links back to it', async () => {
    mount('/library', true)
    expect(await screen.findByRole('heading', { name: 'Data and documents' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Knowledge/ })).toHaveAttribute('href', '/knowledge')
    expect(screen.queryByText('What Agnes knows')).not.toBeInTheDocument()
  })

  it('keeps the map card on the Library with the switch off', async () => {
    mount('/library', false)
    expect(await screen.findByText('What Agnes knows')).toBeInTheDocument()
  })

  it('lists the tables of an open data package', async () => {
    mount('/library?view=data&sel=data_package%3Apkg', true)
    expect(await screen.findByText('Orders')).toBeInTheDocument()
    expect(screen.getByText('1,200 rows')).toBeInTheDocument()
    expect(screen.getByText('Tables · 1')).toBeInTheDocument()
  })

  it('does not fetch package tables with the switch off', async () => {
    mount('/library?view=data&sel=data_package%3Apkg', false)
    await screen.findByRole('dialog')
    expect(calls.some((c) => c.path.endsWith('/detail'))).toBe(false)
  })

  it('shows graph matches as a result group that opens the map', async () => {
    const router = mount('/library?q=pinecrest', true)
    const hit = await screen.findByText('Pinecrest Care')
    expect(screen.getByText('Found in documents')).toBeInTheDocument()
    expect(screen.getByText(/Client · 2 mentions/)).toBeInTheDocument()
    expect(screen.queryByText('What Agnes knows')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Kind/ })).toBeNull()
    await userEvent.click(hit)
    await waitFor(() =>
      expect(router.state.location.search).toMatchObject({ map: 'open', entity: 'c1' }),
    )
  })

  it('keeps graph matches off the other tabs', async () => {
    mount('/library?q=pinecrest', true)
    await screen.findByText('Pinecrest Care')
    await userEvent.click(screen.getAllByRole('link', { name: /^Files/ })[0]!)
    await waitFor(() => expect(screen.queryByText('Pinecrest Care')).not.toBeInTheDocument())
  })

  it('keeps a selected row visible past the cap on All', async () => {
    mount('/library?sel=files%3Af6', true)
    const table = await screen.findByRole('table')
    expect(await within(table).findByText('Report 6')).toBeInTheDocument()
    expect(within(table).queryByText('Report 4')).not.toBeInTheDocument()
  })

  it('does not search the graph without the map or the switch', async () => {
    knowledgeMap = false
    mount('/library?q=pinecrest', true)
    await waitFor(() => expect(calls.some((c) => c.path === '/api/library/page')).toBe(true))
    await new Promise((resolve) => setTimeout(resolve, 200))
    expect(calls.some((c) => c.path === '/api/graph/search')).toBe(false)
  })
})
