import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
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
  quality_reports_shown: false,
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
  definitions: [],
}

function pkg(overrides: Partial<DataPackageDetail> = {}): DataPackageDetail {
  return { ...BASE_PACKAGE, ...overrides }
}

async function findTableLink(name: string) {
  const tables = await waitFor(() => {
    const el = document.getElementById('pkg-tables')
    if (!el) throw new Error('tables section not rendered yet')
    return el
  })
  return within(tables).getByRole('link', { name })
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

  it('renders no access for a 403', async () => {
    mount(PATH, failWith(403))
    expect(await screen.findByText("You don't have access to this package.")).toBeInTheDocument()
  })
})

describe('CatalogPackageDetail — definitions', () => {
  it('lists the definitions the package uses and opens each in Knowledge', async () => {
    mount(
      PATH,
      ok(
        pkg({
          definitions: [
            {
              kind: 'metric',
              id: 'revenue/arr',
              name: 'ARR',
              summary: 'Yearly value.',
              certified: true,
            },
            { kind: 'term', id: 'churn', name: 'Churn', summary: 'Left.', certified: false },
          ],
        }),
      ),
    )
    expect(await screen.findByText('Definitions used here')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'ARR' })).toHaveAttribute(
      'href',
      '/knowledge/definitions?sel=def%3Ametric%3Arevenue%2Farr',
    )
  })

  it('shows nothing when the package has none', async () => {
    mount(PATH, ok(pkg()))
    await screen.findByText('Tables in this package')
    expect(screen.queryByText('Definitions used here')).not.toBeInTheDocument()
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
    expect(back).toHaveTextContent('Revenue Core in Admin')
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

  it.each(['from=123&source=123', 'from=admin&from=admin&source=browse&source=browse'])(
    'uses the default back link and telemetry source for %s',
    async (search) => {
      const requests: string[] = []
      mount(
        `${PATH}?${search}`,
        (request) => {
          requests.push(new URL(request.url).search)
          return json(pkg())
        },
        true,
      )
      await screen.findByRole('heading', { name: 'Revenue Core' })
      expect(document.querySelector('.page-header__back')).toHaveAttribute(
        'href',
        '/library?section=data_package',
      )
      expect(requests).toEqual([''])
    },
  )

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
    await screen.findByText('What was MRR last month?')
    expect(screen.queryByText('Ask Agnes')).not.toBeInTheDocument()
  })

  it('offers Download locally to an auto-member whose package is in the stack but not kept locally', async () => {
    mount(
      PATH,
      ok(pkg({ effective_requirement: 'available', in_stack: true, materialized: false })),
    )
    expect(await screen.findByRole('button', { name: 'Download locally' })).toBeInTheDocument()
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
    expect(screen.queryByRole('button', { name: 'Download locally' })).not.toBeInTheDocument()
    expect(screen.getByText('Coming soon')).toBeInTheDocument()
    expect(screen.getByText(/becomes available once an admin publishes it/)).toBeVisible()
    expect(screen.queryByText('Not downloaded')).not.toBeInTheDocument()
  })

  it('shows no download button and an Automatic note when required', async () => {
    mount(PATH, ok(pkg({ effective_requirement: 'required', in_stack: true, materialized: true })))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.queryByRole('button', { name: 'Download locally' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Remove local copy' })).not.toBeInTheDocument()
    expect(screen.getByText('Automatic')).toBeInTheDocument()
    expect(screen.getByText(/always keeps a local copy/)).toBeVisible()
  })

  it('offers Download locally when available and not in stack, and downloads on click', async () => {
    mount(PATH, ok(pkg({ effective_requirement: 'available', materialized: false })))
    const button = await screen.findByRole('button', { name: 'Download locally' })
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
    const button = await screen.findByRole('button', { name: 'Download locally' })
    handlers.set('POST /api/stack/subscribe', () => json({ detail: 'boom' }, 500))
    fireEvent.click(button)
    expect(await screen.findByText(/Failed to download locally/)).toBeInTheDocument()
  })
})

describe('CatalogPackageDetail — fit panels in About', () => {
  it('shows what the package is and is not a fit for inside About this package', async () => {
    mount(PATH, ok(pkg()))
    const about = (await screen.findByRole('heading', { name: 'About this package' })).closest(
      'section',
    ) as HTMLElement
    expect(within(about).getByRole('region', { name: 'Good fit for' })).toHaveTextContent(
      'Computing MRR',
    )
    expect(within(about).getByRole('region', { name: 'Not a fit for' })).toHaveTextContent(
      'Ad-hoc marketing spend analysis',
    )
  })

  it('keeps About for the fit panels when there is no description', async () => {
    mount(PATH, ok(pkg({ long_description: null })))
    expect(await screen.findByRole('heading', { name: 'About this package' })).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Good fit for' })).toBeInTheDocument()
  })

  it('omits About when there is neither a description nor fit lists', async () => {
    mount(PATH, ok(pkg({ long_description: null, when_to_use: [], when_not_to_use: [] })))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.queryByText('About this package')).not.toBeInTheDocument()
  })
})

describe('CatalogPackageDetail — Tables in this package', () => {
  it('renders a table row with its name, query mode badge and description', async () => {
    mount(PATH, ok(pkg()))
    const link = await findTableLink('orders')
    expect(link).toHaveAttribute('href', '/catalog/t/tbl1')
    const row = link.closest('tr') as HTMLElement
    expect(within(row).getByText('local')).toBeInTheDocument()
    expect(within(row).getByText('One row per order.')).toBeInTheDocument()
  })

  it('shows rows and size as their own columns', async () => {
    mount(PATH, ok(pkg({ tables: [{ ...BASE_PACKAGE.tables[0]!, rows: 125000 }] })))
    const row = (await findTableLink('orders')).closest('tr') as HTMLElement
    expect(within(row).getByText('125,000')).toBeInTheDocument()
    expect(within(row).getByText('3.2 MB')).toBeInTheDocument()
  })

  it('opens the table side panel when the row itself is clicked', async () => {
    mount(PATH, ok(pkg()))
    const row = (await findTableLink('orders')).closest('tr') as HTMLElement
    fireEvent.click(within(row).getByText('One row per order.'))
    expect(await screen.findByRole('dialog')).toHaveTextContent('One row per order')
  })

  it('flags a table with a key gotcha right in its row', async () => {
    mount(PATH, ok(pkg()))
    const row = (await findTableLink('orders')).closest('tr') as HTMLElement
    expect(within(row).getByText('1 key gotcha')).toBeInTheDocument()
  })

  it('lists every key gotcha above the tables, named by its table', async () => {
    mount(PATH, ok(pkg()))
    const note = (await screen.findByText('Watch out for')).closest('div') as HTMLElement
    expect(within(note).getByRole('link', { name: 'orders' })).toHaveAttribute(
      'href',
      '/catalog/t/tbl1',
    )
    expect(within(note).getByText(/order_id is not unique before 2025\./)).toBeInTheDocument()
  })

  it('opens a side panel with grain, platforms, partition, history, gotchas and sample questions', async () => {
    mount(PATH, ok(pkg()))
    fireEvent.click(await screen.findByLabelText('Details for orders'))
    const panel = await screen.findByRole('dialog')
    expect(within(panel).getByText('One row per order')).toBeInTheDocument()
    expect(within(panel).getByText('web · mobile')).toBeInTheDocument()
    expect(within(panel).getByText('order_date')).toBeInTheDocument()
    expect(within(panel).getByText('Full history since 2024.')).toBeInTheDocument()
    expect(within(panel).getByText(/Key gotcha:/)).toBeInTheDocument()
    expect(within(panel).getByText('order_id is not unique before 2025.')).toBeInTheDocument()
    expect(within(panel).getByText('What were total sales last week?')).toBeInTheDocument()
    expect(within(panel).getByText('Open table page').closest('a')).toHaveAttribute(
      'href',
      '/catalog/t/tbl1',
    )
  })

  it('shows a table with no sync and no extended documentation plainly', async () => {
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
    expect(within(row).getByText('Not synced')).toBeInTheDocument()
    expect(within(row).queryByText(/key gotcha/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByLabelText('Details for customers'))
    const panel = await screen.findByRole('dialog')
    expect(within(panel).getByText('Query mode')).toBeInTheDocument()
    expect(within(panel).queryByText('Key gotcha')).not.toBeInTheDocument()
  })

  it('renders an empty state when the package has no tables', async () => {
    mount(PATH, ok(pkg({ tables: [] })))
    expect(
      await screen.findByText(
        'No tables in this package yet. They appear here once an admin adds them.',
      ),
    ).toBeInTheDocument()
  })
})

describe('CatalogPackageDetail — Example questions', () => {
  it('renders each example question', async () => {
    mount(PATH, ok(pkg()))
    expect(await screen.findByText('What was MRR last month?')).toBeInTheDocument()
  })

  it('links the question to a pre-filled chat when the user can chat', async () => {
    mount(PATH, ok(pkg()))
    const link = await screen.findByRole('link', { name: 'What was MRR last month?' })
    expect(link).toHaveAttribute(
      'href',
      `/chat?q=${encodeURIComponent('What was MRR last month?')}`,
    )
  })

  it('explains the copy fallback and offers a copy button when the user cannot chat', async () => {
    mount(PATH, ok(pkg()), false, undefined, false)
    expect(
      await screen.findByText(
        "Chat isn't turned on for your account. Copy a question and ask it in Claude Code.",
      ),
    ).toBeInTheDocument()
    const row = screen.getByText('What was MRR last month?').closest('li') as HTMLElement
    expect(within(row).getByRole('button')).toBeInTheDocument()
  })

  it('omits the section when there are none', async () => {
    mount(PATH, ok(pkg({ example_questions: [] })))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.queryByText('Example questions you can ask')).not.toBeInTheDocument()
  })
})

describe('CatalogPackageDetail — aside facts and owner', () => {
  it('renders the about prose and the header fact strip: tables, size, category, query modes', async () => {
    mount(PATH, ok(pkg()))
    expect(
      await screen.findByText('The canonical revenue tables, refreshed nightly.'),
    ).toBeInTheDocument()
    const facts = screen.getByLabelText('At a glance')
    expect(within(facts).getByText('1')).toBeInTheDocument()
    expect(within(facts).getByText('3.2 MB')).toBeInTheDocument()
    expect(within(facts).getByText('Finance')).toBeInTheDocument()
    expect(within(facts).getByText('local')).toBeInTheDocument()
  })

  it('renders the owner in the fact strip, focusable for the team hint', async () => {
    mount(PATH, ok(pkg()))
    expect(await screen.findByText('Jamie Chen')).toHaveAttribute('tabindex', '0')
  })

  it('omits the owner section when there is no owner', async () => {
    mount(PATH, ok(pkg({ owner_name: null, owner_team: null })))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.queryByText('Owner')).not.toBeInTheDocument()
  })
})

describe('CatalogPackageDetail — admin-only manage link', () => {
  it('offers Manage in Admin from the header ⋯ menu for an admin', async () => {
    mount(PATH, ok(pkg()), true)
    await userEvent.click(await screen.findByLabelText('More actions for Revenue Core'))
    const link = (await screen.findByText('Manage in Admin')).closest('a')
    expect(link).toHaveAttribute('href', '/admin/data-packages/pkg1')
  })

  it('omits the manage action for a non-admin', async () => {
    mount(PATH, ok(pkg()), false)
    await screen.findByText('What was MRR last month?')
    expect(screen.queryByLabelText('More actions for Revenue Core')).not.toBeInTheDocument()
  })
})
