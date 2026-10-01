import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

// The page renders at its real route so the recomposed route — hooks plus one
// <IndexPage> in `sections` mode — is exercised exactly as production mounts
// it (see KnowledgeDigestsPage.test.tsx for the same pattern against the
// pilot's single-list mode).
const INDEX = '/admin/data-packages'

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

const REVENUE = {
  id: 'pkg_0123456789ab',
  name: 'Revenue',
  description: 'Money in',
  category: 'Finance',
  table_count: 4,
  source_types: ['keboola'],
  drilldown_url: '/admin/data-packages/pkg_0123456789ab',
  sharing: [
    { grant_id: 'g1', group_id: 'grp_1', group_name: 'Finance team', requirement: 'required' },
  ],
}
const SALES = {
  id: 'dom_0123456789ab',
  name: 'Sales',
  description: 'Curated knowledge for the Sales domain.',
  items_count: 3,
  required_count: 1,
  drilldown_url: '/corporate-memory#dom_0123456789ab',
  sharing: [],
}
const UNPACKAGED = [
  { id: 'tbl_1', name: 'orders_raw' },
  { id: 'tbl_2', name: 'orders_staging' },
]

function overviewBody(overrides: Record<string, unknown> = {}) {
  return {
    packages: [REVENUE],
    domains: [SALES],
    unpackaged_tables: UNPACKAGED,
    ...overrides,
  }
}

const settle = () => act(async () => void (await new Promise((r) => setTimeout(r, 0))))

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/admin/data-packages/overview', () => json(overviewBody()))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  // Node's Request rejects relative URLs, hence the absolute base in tests only.
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Agnes', brand: 'Agnes' },
    route: INDEX,
    routes: [
      {
        path: INDEX,
        spa: true,
        section_tabs: [
          { label: 'Sources', href: '/admin/data-sources', active: false, chain: true },
          { label: 'Data packages', href: INDEX, active: true, chain: true },
        ],
      },
    ],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [INDEX] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('DataPackagesIndexRoute', () => {
  it('renders the page title', async () => {
    mount()
    expect(await screen.findByRole('heading', { level: 1, name: 'Data' })).toBeTruthy()
  })

  it('shows the unpackaged-tables notice with its fix-it link', async () => {
    mount()
    await screen.findByText('Revenue')
    expect(screen.getByText('2 tables in no package')).toBeTruthy()
    const link = screen.getByRole('link', { name: 'Assign these tables →' })
    expect(link.getAttribute('href')).toBe('/admin/tables?unpackaged=1')
  })

  it('omits the notice with no unpackaged tables', async () => {
    mount({
      'GET /api/admin/data-packages/overview': () => json(overviewBody({ unpackaged_tables: [] })),
    })
    await screen.findByText('Revenue')
    expect(screen.queryByText(/in no package/)).toBeNull()
  })

  it('says so in both sections when the overview request fails', async () => {
    mount({
      'GET /api/admin/data-packages/overview': () => json({ detail: 'boom' }, 500),
    })
    const failed = await screen.findAllByText(/^Failed to load: /)
    expect(failed).toHaveLength(2)
  })

  it('titles both sections', async () => {
    mount()
    await screen.findByText('Revenue')
    expect(screen.getByRole('heading', { level: 2, name: 'Data Packages' })).toBeTruthy()
    expect(screen.getByRole('heading', { level: 2, name: 'Memory Domains' })).toBeTruthy()
  })

  it('carries the head actions', async () => {
    mount()
    await screen.findByText('Revenue')
    expect(
      screen.getByRole('link', { name: 'Suggest packages by bucket' }).getAttribute('href'),
    ).toBe('/admin/tables?group_by_bucket=1')
    expect(screen.getByRole('link', { name: '+ New package' }).getAttribute('href')).toBe(
      '/admin/data-packages/new?from=admin',
    )
  })

  it('reads the unfiltered head count apart from the toolbar count', async () => {
    mount()
    await screen.findByText('Revenue')
    const head = document.querySelector('.apg-sechead__count')
    expect(head?.textContent).toBe('1 package')
    const toolbar = document.querySelector('.fbar__count')
    expect(toolbar?.textContent).toBe('1 package')
  })

  it('reads "0 packages" in the head with none', async () => {
    mount({
      'GET /api/admin/data-packages/overview': () => json(overviewBody({ packages: [] })),
    })
    await screen.findByText('No Data Packages yet')
    expect(document.querySelector('.apg-sechead__count')?.textContent).toBe('0 packages')
  })

  it('labels both search boxes', async () => {
    mount()
    await screen.findByText('Revenue')
    expect(screen.getByLabelText('Search data packages')).toBeTruthy()
    expect(screen.getByLabelText('Search memory domains')).toBeTruthy()
  })

  it('reads the domain head count and its toolbar count', async () => {
    mount()
    await screen.findByText('Sales')
    expect(screen.getByText('1 domain', { selector: '.apg-sechead__count' })).toBeTruthy()
    expect(screen.getByText('1 domain', { selector: '.fbar__count' })).toBeTruthy()
  })

  it('shows the empty state and no search box with zero packages', async () => {
    mount({
      'GET /api/admin/data-packages/overview': () => json(overviewBody({ packages: [] })),
    })
    await screen.findByText('No Data Packages yet')
    expect(screen.getByRole('link', { name: 'Create the first one' })).toBeTruthy()
    expect(screen.queryByLabelText('Search data packages')).toBeNull()
  })

  it('keeps the header row and shows the no-results strip when search matches nothing', async () => {
    mount()
    await screen.findByText('Revenue')
    await userEvent.type(screen.getByLabelText('Search data packages'), 'zzz')
    expect(screen.getByRole('columnheader', { name: 'Package' })).toBeTruthy()
    expect(screen.queryByText('Revenue')).toBeNull()
    expect(screen.getByText('No packages match these filters.').className).toBe('adp-noresults')
    const table = document.querySelector('table.adp-table')
    expect(table?.nextElementSibling?.textContent).toBe('No packages match these filters.')
  })

  it('carries the legacy table classes and a five-column colgroup', async () => {
    mount()
    await screen.findByText('Revenue')
    const table = document.querySelector('.data-table-wrap table') as HTMLTableElement
    expect(table.className).toBe('data-table adp-table data-table--pinned-actions')
    expect(table.querySelectorAll('col')).toHaveLength(5)
  })

  it('wraps each list in an index-section with the page class', async () => {
    mount()
    await screen.findByText('Revenue')
    const sections = document.querySelectorAll('section.index-section.adp-section')
    expect(sections).toHaveLength(2)
  })

  it('renders without the scroll-cue module present', async () => {
    vi.stubGlobal('AgnesTableScrollCue', undefined)
    mount()
    await screen.findByText('Revenue')
    await settle()
  })

  it('renders the section tab strip from the bootstrap', async () => {
    mount()
    await screen.findByText('Revenue')
    const tabs = document.querySelector('.admin-tabs')
    expect(tabs).toBeTruthy()
    expect(screen.getByRole('tab', { name: 'Data packages' }).getAttribute('aria-selected')).toBe(
      'true',
    )
  })
})
