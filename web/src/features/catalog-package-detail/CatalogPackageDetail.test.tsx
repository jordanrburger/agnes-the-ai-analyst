import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import type { DataPackageDetail } from './types'

const PATH = '/catalog/p/revenue-core'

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
    const rawUrl = input instanceof Request ? input.url : input.toString()
    const method = init?.method ?? (input instanceof Request ? input.method : 'GET')
    const url = new URL(rawUrl, 'http://localhost')
    const handler = handlers.get(`${method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${method} ${url.pathname}` }, 500)
    return handler(new Request(url, init))
  })
})
afterEach(() => vi.unstubAllGlobals())

const BASE_PACKAGE: DataPackageDetail = {
  id: 'pkg1',
  slug: 'revenue-core',
  name: 'Revenue Core',
  description: 'Everything about revenue.',
  long_description: 'The canonical revenue tables, refreshed nightly.',
  when_to_use: ['Computing MRR'],
  when_not_to_use: ['Ad-hoc marketing spend analysis'],
  publisher_kind: 'internal',
  category: 'Finance',
  tags: ['finance'],
  owner_name: 'Jamie Chen',
  owner_team: 'Data Platform',
  example_questions: ['What was MRR last month?'],
  tables: [
    {
      id: 'tbl1',
      name: 'orders',
      description: 'One row per order.',
      query_mode: 'local',
      source_type: 'keboola',
      last_sync: '2026-09-20T10:00:00Z',
      size_bytes: 3_400_000,
      grain: 'One row per order',
      platforms: ['web', 'mobile'],
      partition_col: 'order_date',
      history: 'Full history since 2024.',
      gotchas: [{ key: true, body: 'order_id is not unique before 2025.' }],
      sample_questions: ['What were total sales last week?'],
    },
  ],
  effective_requirement: 'available',
  in_stack: false,
  materialized: false,
  deliverable: true,
  total_size_bytes: 3_400_000,
  badges: [],
}

function pkg(overrides: Partial<DataPackageDetail> = {}): DataPackageDetail {
  return { ...BASE_PACKAGE, ...overrides }
}

const ok =
  (p: DataPackageDetail): Handler =>
  () =>
    json(p)
const failWith =
  (status: number): Handler =>
  () =>
    json({ detail: 'boom' }, status)

function mount(
  path: string,
  respond: Handler,
  isAdmin = false,
  detailBack?: { href: string; label: string },
  canChat = true,
) {
  handlers.set('GET /api/data-packages/revenue-core/detail', respond)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: {
      id: '1',
      email: 'analyst@example.com',
      name: 'Ana',
      is_admin: isAdmin,
      can_chat: canChat,
    },
    csrf_token: 'csrf-test',
    instance: { name: 'Agnes', brand: 'Agnes' },
    route: path,
    routes: [
      { path: '/catalog/p/{slug}', spa: true, literal_siblings: [], detail_back: detailBack },
    ],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  return {
    ...render(
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    ),
    router,
  }
}

describe('CatalogPackageDetail — loading and error states', () => {
  it('shows the loading state before the package resolves', async () => {
    mount(PATH, () => new Promise(() => {}))
    expect(await screen.findByText('Loading package…')).toBeInTheDocument()
  })

  it('renders not-found for a 404', async () => {
    mount(PATH, failWith(404))
    expect(await screen.findByText('This package no longer exists.')).toBeInTheDocument()
  })

  it('renders failed for any other error status', async () => {
    mount(PATH, failWith(403))
    expect(await screen.findByText('Failed to load this package.')).toBeInTheDocument()
  })
})

describe('CatalogPackageDetail — header', () => {
  it('renders the package name as the title and the description as the subtitle', async () => {
    mount(PATH, ok(pkg()))
    expect(await screen.findByRole('heading', { name: 'Revenue Core' })).toBeInTheDocument()
    expect(screen.getByText('Everything about revenue.')).toBeInTheDocument()
  })

  it('sets document.title in the "<name> — Data Packages — <instance>" format', async () => {
    mount(PATH, ok(pkg()))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    await waitFor(() => expect(document.title).toBe('Revenue Core — Data Packages — Agnes'))
  })

  it('points the back link at the data-package library section', async () => {
    mount(PATH, ok(pkg()))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    const back = document.querySelector('.page-header__back')
    expect(back).toHaveAttribute('href', '/library?section=data_package')
    expect(back).toHaveTextContent('All data packages')
  })

  it('follows the back destination the server resolved for the route', async () => {
    mount(PATH, ok(pkg()), false, { href: '/data-packages', label: 'All data packages' })
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(document.querySelector('.page-header__back')).toHaveAttribute('href', '/data-packages')
  })

  it('sends an admin who came from the admin page back to that package', async () => {
    mount(`${PATH}?from=admin`, ok(pkg()), true)
    await screen.findByRole('heading', { name: 'Revenue Core' })
    const back = document.querySelector('.page-header__back')
    expect(back).toHaveAttribute('href', '/admin/data-packages/pkg1')
    expect(back).toHaveTextContent('Back to Admin: Revenue Core')
  })

  it('ignores from=admin for a viewer who is not an admin', async () => {
    mount(`${PATH}?from=admin`, ok(pkg()), false)
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(document.querySelector('.page-header__back')).toHaveAttribute(
      'href',
      '/library?section=data_package',
    )
  })

  it('forwards the source search parameter to the detail read', async () => {
    let seen: string | null = null
    mount(`${PATH}?source=browse`, (req) => {
      seen = new URL(req.url).searchParams.get('source')
      return json(pkg())
    })
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(seen).toBe('browse')
  })

  it('re-reads the detail with the new source when only the source changes', async () => {
    const seen: (string | null)[] = []
    const { router } = mount(`${PATH}?source=browse`, (req) => {
      seen.push(new URL(req.url).searchParams.get('source'))
      return json(pkg())
    })
    await screen.findByRole('heading', { name: 'Revenue Core' })
    await router.navigate({
      to: '/catalog/p/$slug',
      params: { slug: 'revenue-core' },
      search: { source: 'library' },
    })
    await waitFor(() => expect(seen).toEqual(['browse', 'library']))
  })

  it('links "Ask Agnes" to a pre-filled chat question naming the package', async () => {
    mount(PATH, ok(pkg()))
    const link = await screen.findByRole('link', { name: 'Ask Agnes' })
    expect(link.getAttribute('href')).toContain(encodeURIComponent('Revenue Core'))
  })

  it('hides "Ask Agnes" when the user cannot chat', async () => {
    mount(PATH, ok(pkg()), false, undefined, false)
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.queryByRole('link', { name: 'Ask Agnes' })).not.toBeInTheDocument()
  })

  it('offers Keep a local copy to an auto-member whose package is in the stack but not kept locally', async () => {
    mount(
      PATH,
      ok(pkg({ effective_requirement: 'available', in_stack: true, materialized: false })),
    )
    expect(await screen.findByRole('button', { name: 'Keep a local copy' })).toBeInTheDocument()
    expect(screen.getByText('Not downloaded')).toBeInTheDocument()
  })
})

describe('CatalogPackageDetail — availability and subscribe/unsubscribe', () => {
  it('offers no download for a package that is not deliverable yet', async () => {
    mount(
      PATH,
      ok(pkg({ effective_requirement: 'available', materialized: false, deliverable: false })),
    )
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.queryByRole('button', { name: 'Keep a local copy' })).not.toBeInTheDocument()
    expect(screen.getByText('Coming soon')).toBeInTheDocument()
    expect(screen.queryByText('Not downloaded')).not.toBeInTheDocument()
  })

  it('shows no download button and an Automatic note when required', async () => {
    mount(PATH, ok(pkg({ effective_requirement: 'required', in_stack: true, materialized: true })))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.queryByRole('button', { name: 'Keep a local copy' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Remove local copy' })).not.toBeInTheDocument()
    expect(screen.getByText('Automatic')).toBeInTheDocument()
  })

  it('offers Keep a local copy when available and not in stack, and downloads on click', async () => {
    mount(PATH, ok(pkg({ effective_requirement: 'available', materialized: false })))
    const button = await screen.findByRole('button', { name: 'Keep a local copy' })
    handlers.set('POST /api/stack/subscribe', () => json({}))
    handlers.set(
      'GET /api/data-packages/revenue-core/detail',
      ok(pkg({ in_stack: true, materialized: true })),
    )
    fireEvent.click(button)
    expect(await screen.findByText('Downloaded locally')).toBeInTheDocument()
  })

  it('offers Remove local copy when available and in stack, and removes on click', async () => {
    mount(PATH, ok(pkg({ effective_requirement: 'available', in_stack: true, materialized: true })))
    const button = await screen.findByRole('button', { name: 'Remove local copy' })
    handlers.set('DELETE /api/stack/subscription/data_package/pkg1', () => json({}))
    handlers.set('GET /api/data-packages/revenue-core/detail', ok(pkg({ materialized: false })))
    fireEvent.click(button)
    expect(await screen.findByText('Local copy removed')).toBeInTheDocument()
  })

  it('toasts an error when the download fails', async () => {
    mount(PATH, ok(pkg({ effective_requirement: 'available', materialized: false })))
    const button = await screen.findByRole('button', { name: 'Keep a local copy' })
    handlers.set('POST /api/stack/subscribe', () => json({ detail: 'boom' }, 500))
    fireEvent.click(button)
    expect(await screen.findByText(/Failed to download locally/)).toBeInTheDocument()
  })
})

describe('CatalogPackageDetail — When to reach for it', () => {
  it('renders when-to-use and when-not-to-use bullets', async () => {
    mount(PATH, ok(pkg()))
    expect(await screen.findByText('Computing MRR')).toBeInTheDocument()
    expect(screen.getByText('Ad-hoc marketing spend analysis')).toBeInTheDocument()
  })

  it('omits the section when both lists are empty', async () => {
    mount(PATH, ok(pkg({ when_to_use: [], when_not_to_use: [] })))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.queryByText('When to reach for it')).not.toBeInTheDocument()
  })
})

describe('CatalogPackageDetail — Tables in this package', () => {
  it('renders a table row with its name, query mode badge and description', async () => {
    mount(PATH, ok(pkg()))
    const link = await screen.findByRole('link', { name: 'orders' })
    expect(link).toHaveAttribute('href', '/catalog/t/tbl1')
    const row = link.closest('tr') as HTMLElement
    expect(within(row).getByText('local')).toBeInTheDocument()
    expect(within(row).getByText('One row per order.')).toBeInTheDocument()
  })

  it('expands a table row to show grain, platforms, partition, history, gotchas and sample questions', async () => {
    mount(PATH, ok(pkg()))
    const row = (await screen.findByText('orders')).closest('tr') as HTMLElement
    expect(within(row).getByText('One row per order')).toBeInTheDocument()
    expect(within(row).getByText('web · mobile')).toBeInTheDocument()
    expect(within(row).getByText('order_date')).toBeInTheDocument()
    expect(within(row).getByText('Full history since 2024.')).toBeInTheDocument()
    expect(within(row).getByText('Key gotcha')).toBeInTheDocument()
    expect(within(row).getByText('order_id is not unique before 2025.')).toBeInTheDocument()
    expect(within(row).getByText('What were total sales last week?')).toBeInTheDocument()
  })

  it('shows an empty-state line for a table with no extended documentation', async () => {
    mount(
      PATH,
      ok(
        pkg({
          tables: [
            {
              id: 'tbl2',
              name: 'customers',
              description: null,
              query_mode: 'local',
              source_type: 'keboola',
              last_sync: null,
              size_bytes: 0,
              grain: null,
              platforms: [],
              partition_col: null,
              history: null,
              gotchas: [],
              sample_questions: [],
            },
          ],
        }),
      ),
    )
    const row = (await screen.findByText('customers')).closest('tr') as HTMLElement
    expect(
      within(row).getByText('No extended documentation yet for this table.'),
    ).toBeInTheDocument()
  })

  it('renders an empty state when the package has no tables', async () => {
    mount(PATH, ok(pkg({ tables: [] })))
    expect(await screen.findByText('No tables in this package yet.')).toBeInTheDocument()
  })

  it('stacks each table as a card on a phone, with nothing hidden past the edge', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === '(max-width: 767px)',
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    }))
    const { container } = mount(PATH, ok(pkg()))
    const link = await screen.findByRole('link', { name: 'orders' })
    expect(container.querySelector('table')).toBeNull()
    const card = link.closest('.index-card') as HTMLElement
    expect(within(card).getByText('local')).toBeInTheDocument()
    expect(within(card).getByText('One row per order.')).toBeInTheDocument()
    expect(within(card).getByText(/^Last sync 2026-09-20 · /)).toBeInTheDocument()
    expect(within(card).getByText('Key gotcha')).toBeInTheDocument()
  })
})

describe('CatalogPackageDetail — Example questions', () => {
  it('renders each example question', async () => {
    mount(PATH, ok(pkg()))
    expect(await screen.findByText('What was MRR last month?')).toBeInTheDocument()
  })

  it('omits the section when there are none', async () => {
    mount(PATH, ok(pkg({ example_questions: [] })))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.queryByText('Example questions you can ask')).not.toBeInTheDocument()
  })
})

describe('CatalogPackageDetail — aside facts and owner', () => {
  it('renders the about prose, table count, size, category and query modes', async () => {
    mount(PATH, ok(pkg()))
    expect(
      await screen.findByText('The canonical revenue tables, refreshed nightly.'),
    ).toBeInTheDocument()
    const facts = document.getElementById('pkg-facts') as HTMLElement
    expect(within(facts).getByText('1')).toBeInTheDocument()
    expect(within(facts).getByText('3.2 MiB')).toBeInTheDocument()
    expect(within(facts).getByText('Finance')).toBeInTheDocument()
    expect(within(facts).getByText('local')).toBeInTheDocument()
  })

  it('renders the owner name and team', async () => {
    mount(PATH, ok(pkg()))
    expect(await screen.findByText('Jamie Chen')).toBeInTheDocument()
    expect(screen.getByText('Data Platform')).toBeInTheDocument()
  })

  it('omits the owner section when there is no owner', async () => {
    mount(PATH, ok(pkg({ owner_name: null, owner_team: null })))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.queryByText('Owner')).not.toBeInTheDocument()
  })
})

describe('CatalogPackageDetail — admin-only manage link', () => {
  it('shows a Manage in Admin link for an admin', async () => {
    mount(PATH, ok(pkg()), true)
    const link = await screen.findByRole('link', { name: 'Manage in Admin' })
    expect(link).toHaveAttribute('href', '/admin/data-packages/pkg1')
  })

  it('omits the manage link for a non-admin', async () => {
    mount(PATH, ok(pkg()), false)
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.queryByText('Manage in Admin')).not.toBeInTheDocument()
  })
})
