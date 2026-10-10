import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import type { PackageOverview } from './types'

// Renders at its real route — the recomposed page (route file + DetailPage +
// sections/notes) exercised exactly as production mounts it, same pattern as
// features/knowledge-digests/KnowledgeDigestsPage.test.tsx. The mounted URL
// carries no `?from=…` by default; the three back-link/note forms below vary
// the FIXTURE's `preview`/`group` instead, since those come from the server
// response, not from re-deriving the query string client-side.
const PATH = '/admin/data-packages/pkg1'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; search: string }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    calls.push({ method: req.method, path: url.pathname, search: url.search })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const BASE_OVERVIEW: PackageOverview = {
  package: {
    id: 'pkg1',
    slug: 'revenue-core',
    name: 'Revenue Core',
    description: 'Quarterly revenue rollups.',
    status: 'prod',
    category: 'Revenue Ops',
    owner_name: null,
  },
  tables: [
    {
      id: 't1',
      name: 'orders',
      bucket: 'in.c-sales',
      source_type: 'keboola',
      mode: { label: 'Synced copy', word: 'local' },
      last_sync: '2026-09-20T10:00:00Z',
      age_minutes: 30,
      status: null,
      missing: false,
    },
    {
      id: 't2',
      name: 'legacy_leads',
      bucket: null,
      source_type: 'keboola',
      mode: { label: 'Synced copy', word: 'local' },
      last_sync: null,
      age_minutes: null,
      status: null,
      missing: true,
    },
  ],
  source_types: ['keboola'],
  sharing: [
    {
      grant_id: 'gr1',
      group_id: 'g1',
      group_name: 'Finance',
      requirement: 'required',
      member_count: 4,
      is_everyone: false,
    },
  ],
  delivery: {
    auto_people: 4,
    pulled: 3,
    stale: 1,
    optional_only: 0,
    cutoff_days: 14,
    withheld: null,
    withheld_status: null,
    nothing_to_deliver: false,
  },
  preview: null,
  group: null,
  newest_sync: '2026-09-20T10:00:00Z',
  newest_sync_age_minutes: 30,
}

function overview(overrides: Partial<PackageOverview> = {}): PackageOverview {
  return { ...BASE_OVERVIEW, ...overrides }
}

const factBand = () => document.querySelector('.fact-strip') as HTMLElement

const ok =
  (o: PackageOverview): Handler =>
  () =>
    json(o)
const failWith =
  (status: number): Handler =>
  () =>
    json({ detail: 'boom' }, status)

function mount(path: string, respond: Handler) {
  handlers.set('GET /api/admin/data-packages/pkg1/overview', respond)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Agnes', brand: 'Agnes' },
    route: path,
    // Independent of web/spa-routes.json's real `spa: false` — this harness
    // mounts the file route directly, same convention as the knowledge-digests
    // pilot's test.
    routes: [{ path: PATH, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('DataPackageDetail — loading and error states', () => {
  it('shows the loading state before the overview resolves', async () => {
    mount(PATH, () => new Promise(() => {})) // never resolves
    expect(await screen.findByText('Loading package…')).toBeInTheDocument()
  })

  it('renders not-found for a 404', async () => {
    mount(PATH, failWith(404))
    expect(await screen.findByText('This package no longer exists.')).toBeInTheDocument()
  })

  it('renders failed for any other error status', async () => {
    mount(PATH, failWith(500))
    expect(await screen.findByText('Failed to load this package.')).toBeInTheDocument()
  })
})

describe('DataPackageDetail — header', () => {
  it('renders the package name as the title and the description as the subtitle', async () => {
    mount(PATH, ok(overview()))
    expect(await screen.findByRole('heading', { name: 'Revenue Core' })).toBeInTheDocument()
    expect(screen.getByText('Quarterly revenue rollups.')).toBeInTheDocument()
  })

  it('falls back to the no-description text when the package has none', async () => {
    mount(PATH, ok(overview({ package: { ...BASE_OVERVIEW.package, description: null } })))
    expect(
      await screen.findByText('No description yet — analysts see this text in their Library.'),
    ).toBeInTheDocument()
  })

  it('sets document.title in the legacy "<name> — Data — <instance>" format', async () => {
    mount(PATH, ok(overview()))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    await waitFor(() => expect(document.title).toBe('Revenue Core — Data — Agnes'))
  })

  it('names the destination on the default back link', async () => {
    mount(PATH, ok(overview()))
    const back = await screen.findByRole('link', { name: 'All data packages' })
    expect(back).toHaveAttribute('href', '/admin/data-packages')
  })

  it('points the back link at the preview when arriving from Simulate', async () => {
    mount(
      PATH,
      ok(
        overview({
          preview: {
            user_id: 'u1',
            name: 'Bob',
            groups: ['Finance'],
            back_href: '/admin/access?lens=simulate&user=u1',
          },
        }),
      ),
    )
    const back = await screen.findByRole('link', { name: "Bob's access preview" })
    expect(back).toHaveAttribute('href', '/admin/access?lens=simulate&user=u1')
  })

  it('points the back link at the group when arriving from the Access group lens', async () => {
    mount(
      PATH,
      ok(
        overview({
          group: { group_id: 'g1', name: 'Finance', back_href: '/admin/access?group=g1' },
        }),
      ),
    )
    const back = await screen.findByRole('link', { name: 'Finance access' })
    expect(back).toHaveAttribute('href', '/admin/access?group=g1')
    expect(screen.queryByText(/Back to/)).not.toBeInTheDocument()
  })
})

describe('DataPackageDetail — header contract', () => {
  it('shows one Live status badge for a delivered package and no Status fact', async () => {
    mount(PATH, ok(overview()))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.getByText('Live')).toBeInTheDocument()
    expect(screen.queryByText('Status')).not.toBeInTheDocument()
    expect(screen.getByText('Data package')).toBeInTheDocument()
  })

  it('shows Draft for a hidden package and Coming soon for an undeliverable one', async () => {
    const draft = mount(
      PATH,
      ok(overview({ delivery: { ...BASE_OVERVIEW.delivery, withheld: 'hidden' } })),
    )
    expect(await screen.findByText('Draft')).toBeInTheDocument()
    draft.unmount()
    mount(
      PATH,
      ok(overview({ delivery: { ...BASE_OVERVIEW.delivery, withheld: 'undeliverable' } })),
    )
    expect(await screen.findByText('Coming soon')).toBeInTheDocument()
  })

  it('renders the facts band with tables, sharing, reach and freshness', async () => {
    mount(PATH, ok(overview()))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    const band = factBand()
    expect(band).toHaveTextContent('Tables2')
    expect(band).toHaveTextContent('Shared with1 group')
    expect(band).toHaveTextContent('Reaches4 automatically')
    expect(band).toHaveTextContent('Freshness30 min ago')
    expect(band).not.toHaveTextContent('Owner')
  })

  it('keeps Source and Category in the aside', async () => {
    mount(PATH, ok(overview()))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.getByText('Source')).toBeInTheDocument()
    expect(screen.getByText('Revenue Ops')).toBeInTheDocument()
  })

  it('offers Edit package as the primary and Open analyst page as the secondary action', async () => {
    mount(PATH, ok(overview()))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.getByRole('link', { name: 'Edit package' })).toHaveAttribute(
      'href',
      '/admin/data-packages/pkg1/edit',
    )
    expect(screen.getByRole('link', { name: 'Open analyst page' })).toHaveAttribute(
      'href',
      '/catalog/p/revenue-core?from=admin',
    )
  })

  it('omits the analyst-page link when the package has no slug', async () => {
    mount(PATH, ok(overview({ package: { ...BASE_OVERVIEW.package, slug: null } })))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.queryByRole('link', { name: 'Open analyst page' })).not.toBeInTheDocument()
  })
})

describe('DataPackageDetail — arrival notes', () => {
  it('renders the preview note naming the person and their groups', async () => {
    mount(
      PATH,
      ok(
        overview({
          preview: { user_id: 'u1', name: 'Bob', groups: ['Finance', 'Ops'], back_href: '/x' },
        }),
      ),
    )
    const note = (await screen.findByText(/Fixing access for Bob/)).closest('#apd-preview-note')
    expect(note).not.toBeNull()
    expect(note).toHaveTextContent('their groups: Finance, Ops')
    expect(within(note as HTMLElement).queryByRole('link')).not.toBeInTheDocument()
  })

  it('renders the group note instead of the preview note when both would apply', async () => {
    mount(
      PATH,
      ok(
        overview({
          preview: { user_id: 'u1', name: 'Bob', groups: [], back_href: '/x' },
          group: { group_id: 'g1', name: 'Finance', back_href: '/y' },
        }),
      ),
    )
    await screen.findByText(/Fixing access for Bob/)
    expect(screen.queryByText(/Opened from/)).not.toBeInTheDocument()
  })

  it('renders the no-tables warning without repeating the section action', async () => {
    mount(PATH, ok(overview({ tables: [] })))
    const note = (await screen.findByText('This package carries no tables')).closest('.note')
    expect(within(note as HTMLElement).queryByRole('link')).not.toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: '+ Add tables' })).toHaveLength(1)
  })

  it('renders the unshared warning only when nobody is granted the package', async () => {
    mount(PATH, ok(overview({ sharing: [] })))
    const note = (await screen.findByText('Shared with nobody')).closest('.note')
    expect(within(note as HTMLElement).queryByRole('link')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Edit access' })).toBeInTheDocument()
  })

  it('shows at most two notes', async () => {
    mount(
      PATH,
      ok(
        overview({
          tables: [],
          sharing: [],
          preview: { user_id: 'u1', name: 'Bob', groups: [], back_href: '/x' },
        }),
      ),
    )
    await screen.findByText('This package carries no tables')
    expect(document.querySelectorAll('.note')).toHaveLength(2)
    expect(screen.getByText('Shared with nobody')).toBeInTheDocument()
    expect(screen.queryByText(/Fixing access for Bob/)).not.toBeInTheDocument()
  })

  it('renders the group note without an action link when the package is shared', async () => {
    mount(PATH, ok(overview({ group: { group_id: 'g1', name: 'Finance', back_href: '/y' } })))
    const note = (await screen.findByText(/Sharing below shows every group/)).closest('.note')
    expect(note).toHaveTextContent('Finance is marked.')
    expect(within(note as HTMLElement).queryByRole('link')).not.toBeInTheDocument()
  })

  it('renders the group note saying the group lacks the package when it is shared with nobody', async () => {
    mount(
      PATH,
      ok(overview({ sharing: [], group: { group_id: 'g1', name: 'Finance', back_href: '/y' } })),
    )
    expect(await screen.findByText(/Finance doesn't have this package yet\./)).toBeInTheDocument()
  })

  it('shows a Proof of concept badge for a poc package', async () => {
    mount(PATH, ok(overview({ package: { ...BASE_OVERVIEW.package, status: 'poc' } })))
    expect(await screen.findByText('Proof of concept')).toBeInTheDocument()
  })

  it('omits the unshared warning once the package is shared', async () => {
    mount(PATH, ok(overview()))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.queryByText('Shared with nobody')).not.toBeInTheDocument()
  })
})

describe('DataPackageDetail — Tables section', () => {
  it('renders each table row with its bucket, mode and freshness', async () => {
    mount(PATH, ok(overview()))
    const row = (await screen.findByText('orders')).closest('tr') as HTMLElement
    expect(within(row).getByText('in.c-sales')).toBeInTheDocument()
    expect(within(row).getByText('Synced copy')).toBeInTheDocument()
    expect(within(row).getByText('local')).toBeInTheDocument()
    expect(within(row).getByText('30 min ago')).toBeInTheDocument()
  })

  it('marks a table no longer in the registry and shows "never" for an unsynced one', async () => {
    mount(PATH, ok(overview()))
    const row = (await screen.findByText('legacy_leads')).closest('tr') as HTMLElement
    expect(within(row).getByText('no longer in the table registry')).toBeInTheDocument()
    expect(within(row).getByText('never')).toBeInTheDocument()
  })

  it('stacks each table as a card on a phone, keeping its mode and freshness', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === '(max-width: 640px)',
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    }))
    mount(PATH, ok(overview()))
    const card = (await screen.findByText('orders')).closest('.index-card') as HTMLElement
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(within(card).getByText('in.c-sales')).toBeInTheDocument()
    expect(within(card).getByText('local')).toBeInTheDocument()
    expect(within(card).getByText(/synced 30 min ago/)).toBeInTheDocument()
    const stale = screen.getByText('legacy_leads').closest('.index-card') as HTMLElement
    expect(within(stale).getByText('no longer in the table registry')).toBeInTheDocument()
    expect(within(stale).getByText('never synced')).toBeInTheDocument()
  })

  it('renders the empty-tables state instead of a table when there are none', async () => {
    mount(PATH, ok(overview({ tables: [] })))
    expect(
      await screen.findByText('No tables yet. Add tables so members of granted groups get them.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: '+ Add tables' })).toHaveAttribute(
      'href',
      '/admin/data-packages/pkg1/edit',
    )
  })
})

describe('DataPackageDetail — Sharing section', () => {
  it('renders one share row per group, with its member count and tier', async () => {
    mount(PATH, ok(overview()))
    const row = (await screen.findByText('Finance')).closest('.apd-share-row') as HTMLElement
    expect(within(row).getByText('4 members · gets it automatically')).toBeInTheDocument()
  })

  it('renders an Everyone grant as the whole company, not a member count', async () => {
    mount(
      PATH,
      ok(
        overview({
          sharing: [
            {
              grant_id: 'gr2',
              group_id: 'everyone',
              group_name: 'Everyone',
              requirement: 'available',
              member_count: 50,
              is_everyone: true,
            },
          ],
        }),
      ),
    )
    const row = (await screen.findByText('Everyone')).closest('.apd-share-row') as HTMLElement
    expect(row).toHaveTextContent('the whole company — every account · can add it themselves')
    expect(row.querySelector('.apd-ava')).toHaveClass('is-everyone')
  })

  it('links Edit access to the builder', async () => {
    mount(PATH, ok(overview()))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.getByRole('link', { name: 'Edit access' })).toHaveAttribute(
      'href',
      '/admin/data-packages/pkg1/edit',
    )
  })

  it('footnotes the section with a link to the group Access workspace', async () => {
    mount(PATH, ok(overview()))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.getByRole('link', { name: "group's Access workspace" })).toHaveAttribute(
      'href',
      '/admin/access',
    )
  })

  it('renders the delivery breakdown lines', async () => {
    mount(PATH, ok(overview()))
    await screen.findByText('4 people get this automatically.')
    expect(
      screen.getByText('3 have it on their machine (pulled in the last 14 days).'),
    ).toBeInTheDocument()
    expect(
      screen.getByText('1 has not pulled since — shared, not yet delivered.'),
    ).toBeInTheDocument()
  })
})

describe('DataPackageDetail — reach and owner facts', () => {
  it('renders a draft package as reaching nobody', async () => {
    mount(PATH, ok(overview({ delivery: { ...BASE_OVERVIEW.delivery, withheld: 'hidden' } })))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(factBand()).toHaveTextContent('ReachesNobody')
    expect(screen.queryByText(/— draft/)).not.toBeInTheDocument()
  })

  it('renders a coming-soon package as reaching nobody yet', async () => {
    mount(
      PATH,
      ok(overview({ delivery: { ...BASE_OVERVIEW.delivery, withheld: 'undeliverable' } })),
    )
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(factBand()).toHaveTextContent('ReachesNobody yet')
  })

  it('renders the owner fact only when the package has one', async () => {
    mount(PATH, ok(overview({ package: { ...BASE_OVERVIEW.package, owner_name: 'Ada' } })))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.getByText('Owner')).toBeInTheDocument()
    expect(screen.getByText('Ada')).toBeInTheDocument()
  })

  it('omits the owner fact when the package has none', async () => {
    mount(PATH, ok(overview()))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    expect(screen.queryByText('Owner')).not.toBeInTheDocument()
  })
})

describe('DataPackageDetail — request shape', () => {
  it('sends the access-lens group param only when arriving from the Access group lens', async () => {
    mount('/admin/data-packages/pkg1?from=access&group=g1', ok(overview()))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    const call = calls.find((c) => c.path === '/api/admin/data-packages/pkg1/overview')
    expect(call?.search).toBe('?from=access&group=g1')
  })

  it('treats an unfamiliar arrival value as no arrival context, like the Jinja page', async () => {
    mount('/admin/data-packages/pkg1?from=admin&group=g1', ok(overview()))
    const back = await screen.findByRole('link', { name: 'All data packages' })
    expect(back).toHaveAttribute('href', '/admin/data-packages')
    const call = calls.find((c) => c.path === '/api/admin/data-packages/pkg1/overview')
    expect(call?.search).toBe('')
  })

  it('sends a numeric-looking group id as the id it is', async () => {
    mount('/admin/data-packages/pkg1?from=access&group=42', ok(overview()))
    await screen.findByRole('heading', { name: 'Revenue Core' })
    const call = calls.find((c) => c.path === '/api/admin/data-packages/pkg1/overview')
    expect(call?.search).toBe('?from=access&group=42')
  })
})
