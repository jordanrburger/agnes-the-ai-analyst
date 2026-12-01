import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import type { CatalogTableDetail } from './types'

const PATH = '/catalog/t/tbl1'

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

const BASE_TABLE: CatalogTableDetail = {
  id: 'tbl1',
  name: 'orders',
  description: 'One row per order.',
  color: null,
  icon: null,
  query_mode: 'local',
  source_type: 'keboola',
  rows: 125000,
  size_bytes: 3_400_000,
  last_sync: '2026-09-20T10:00:00Z',
  columns: [
    { name: 'order_id', type: 'VARCHAR', nullable: false, masked: false },
    { name: 'customer_email', type: 'VARCHAR', nullable: true, masked: true },
  ],
  parent_packages: [{ slug: 'revenue-core', name: 'Revenue Core' }],
  pairs_well_with: [{ id: 'tbl2', name: 'customers' }],
  sample_questions: ['What were total sales last week?'],
  things_to_know: 'Refreshed nightly around 02:00 UTC.',
  grain: null,
  platforms: [],
  partition_col: null,
  history: null,
  gotchas: [],
}

function table(overrides: Partial<CatalogTableDetail> = {}): CatalogTableDetail {
  return { ...BASE_TABLE, ...overrides }
}

const ok =
  (t: CatalogTableDetail): Handler =>
  () =>
    json(t)
const failWith =
  (status: number): Handler =>
  () =>
    json({ detail: 'boom' }, status)

function mount(
  path: string,
  respond: Handler,
  canChat = true,
  chatReturn?: { href: string; label: string },
) {
  handlers.set('GET /api/catalog/tables/tbl1', respond)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: {
      id: '1',
      email: 'analyst@example.com',
      name: 'Ana',
      is_admin: false,
      can_chat: canChat,
    },
    csrf_token: 'csrf-test',
    instance: { name: 'Agnes', brand: 'Agnes' },
    route: path,
    routes: [{ path: PATH, spa: true }],
    ...(chatReturn ? { chat_return: chatReturn } : {}),
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('CatalogTableDetail — loading and error states', () => {
  it('shows the loading state before the table resolves', async () => {
    mount(PATH, () => new Promise(() => {}))
    expect(await screen.findByText('Loading table…')).toBeInTheDocument()
  })

  it('renders not-found for a 404', async () => {
    mount(PATH, failWith(404))
    expect(await screen.findByText('This table no longer exists.')).toBeInTheDocument()
  })

  it('renders no access for a 403', async () => {
    mount(PATH, failWith(403))
    expect(await screen.findByText("You don't have access to this table.")).toBeInTheDocument()
  })
})

describe('CatalogTableDetail — header', () => {
  it('renders the table name as the title and the description as the subtitle', async () => {
    mount(PATH, ok(table()))
    expect(await screen.findByRole('heading', { name: 'orders' })).toBeInTheDocument()
    expect(screen.getByText('One row per order.')).toBeInTheDocument()
  })

  it('sets document.title in the "<name> — Table — <instance>" format', async () => {
    mount(PATH, ok(table()))
    await screen.findByRole('heading', { name: 'orders' })
    await waitFor(() => expect(document.title).toBe('orders — Table — Agnes'))
  })

  it('points the back link at the first parent package', async () => {
    mount(PATH, ok(table()))
    await screen.findByRole('heading', { name: 'orders' })
    const back = document.querySelector('.page-header__back')
    expect(back).toHaveAttribute('href', '/catalog/p/revenue-core')
    expect(back).toHaveTextContent('Revenue Core')
  })

  it('falls back to the catalog list when the table belongs to no package', async () => {
    mount(PATH, ok(table({ parent_packages: [] })))
    const back = await screen.findByRole('link', { name: 'All data' })
    expect(back).toHaveAttribute('href', '/catalog?kind=data')
  })

  it('sends the back link to the conversation when opened from a chat citation', async () => {
    mount(PATH, ok(table()), true, {
      href: '/chat?session=chat_abc-1',
      label: 'Back to the conversation',
    })
    const back = await screen.findByRole('link', { name: 'Back to the conversation' })
    expect(back).toHaveAttribute('href', '/chat?session=chat_abc-1')
  })
})

describe('CatalogTableDetail — Columns section', () => {
  it('renders each column with its type, nullability and a masked badge', async () => {
    mount(PATH, ok(table()))
    const row = (await screen.findByText('customer_email')).closest('tr') as HTMLElement
    expect(row.textContent).toContain('masked')
    expect(row.textContent).toContain('VARCHAR')
    expect(row.textContent).toContain('nullable')
  })

  it('says when a table has no column details yet', async () => {
    mount(PATH, ok(table({ columns: [] })))
    await screen.findByRole('heading', { name: 'orders' })
    expect(screen.getByRole('heading', { name: 'Columns' })).toBeInTheDocument()
    expect(screen.getByText(/No column details yet/)).toBeInTheDocument()
  })
})

describe('CatalogTableDetail — Good to know and Example questions', () => {
  it('renders the things-to-know prose', async () => {
    mount(PATH, ok(table()))
    expect(await screen.findByText('Refreshed nightly around 02:00 UTC.')).toBeInTheDocument()
  })

  it('links a sample question to a prefilled chat when the user can chat', async () => {
    mount(PATH, ok(table()))
    const link = await screen.findByRole('link', { name: 'What were total sales last week?' })
    expect(link).toHaveAttribute(
      'href',
      `/chat?q=${encodeURIComponent('What were total sales last week?')}`,
    )
  })

  it('offers sample questions to copy, with a note, without chat access', async () => {
    mount(PATH, ok(table()), false)
    const title = await screen.findByText('What were total sales last week?')
    expect(title.closest('a')).toBeNull()
    expect(screen.getByText(/Chat isn't turned on for your account/)).toBeInTheDocument()
  })
})

describe('CatalogTableDetail — gotchas and shape of the data', () => {
  it('raises key gotchas in a warning callout under the header', async () => {
    mount(PATH, ok(table({ gotchas: [{ key: true, body: 'order_id repeats before 2025.' }] })))
    const body = await screen.findByText('order_id repeats before 2025.')
    expect(body.closest('.detail-page__main')).toBeNull()
    expect(screen.getByText('Key gotcha')).toHaveClass('note__heading')
  })

  it('lists other gotchas under Good to know', async () => {
    mount(PATH, ok(table({ gotchas: [{ key: false, body: 'Refunds arrive a day late.' }] })))
    const note = await screen.findByText('Refunds arrive a day late.')
    expect(note.closest('#td-things-to-know')).not.toBeNull()
    expect(screen.queryByText('Key gotcha')).not.toBeInTheDocument()
  })

  it('shows grain, history, partition and platforms as the shape of the data', async () => {
    mount(
      PATH,
      ok(
        table({
          grain: 'One row per order',
          history: 'Full history since 2024',
          partition_col: 'order_date',
          platforms: ['web', 'mobile'],
        }),
      ),
    )
    const shape = (await screen.findByText('Shape of the data')).closest('section') as HTMLElement
    expect(within(shape).getByText('One row per order')).toBeInTheDocument()
    expect(within(shape).getByText('Full history since 2024')).toBeInTheDocument()
    expect(within(shape).getByText('order_date')).toBeInTheDocument()
    expect(within(shape).getByText('web · mobile')).toBeInTheDocument()
  })

  it('omits the shape section when the table has no structured docs', async () => {
    mount(PATH, ok(table()))
    await screen.findByRole('heading', { name: 'orders' })
    expect(screen.queryByText('Shape of the data')).not.toBeInTheDocument()
  })
})

describe('CatalogTableDetail — At a glance', () => {
  it('renders the query mode, row count and size in the header fact strip', async () => {
    mount(PATH, ok(table()))
    await screen.findByRole('heading', { name: 'orders' })
    const facts = screen.getByLabelText('At a glance')
    expect(within(facts).getByText('local')).toBeInTheDocument()
    expect(within(facts).getByText('125,000')).toBeInTheDocument()
    expect(within(facts).getByText('3.2 MB')).toBeInTheDocument()
  })

  it('omits rows and size facts when the table has neither', async () => {
    mount(PATH, ok(table({ rows: null, size_bytes: null })))
    await screen.findByRole('heading', { name: 'orders' })
    expect(screen.queryByText('Rows')).not.toBeInTheDocument()
    expect(screen.queryByText('Size')).not.toBeInTheDocument()
  })
})

describe('CatalogTableDetail — Reference', () => {
  function reference(): HTMLElement | null {
    return document.getElementById('td-reference')
  }

  it('lists only the Identifier when the id differs from the name and the band has enough facts', async () => {
    mount(PATH, ok(table()))
    await screen.findByRole('heading', { name: 'orders' })
    const ref = reference() as HTMLElement
    expect(within(ref).getByText('Identifier')).toBeInTheDocument()
    expect(within(ref).getByText('tbl1')).toBeInTheDocument()
    expect(within(ref).queryByText('Query mode')).not.toBeInTheDocument()
  })

  it('also lists Query mode when the header band would have fewer than two facts', async () => {
    mount(PATH, ok(table({ rows: null, size_bytes: null, last_sync: null })))
    await screen.findByRole('heading', { name: 'orders' })
    const ref = reference() as HTMLElement
    expect(within(ref).getByText('Query mode')).toBeInTheDocument()
    expect(within(ref).getByText('Identifier')).toBeInTheDocument()
  })

  it('omits the group when the id equals the name and the band has enough facts', async () => {
    mount(PATH, ok(table({ id: 'orders' })))
    await screen.findByRole('heading', { name: 'orders' })
    expect(reference()).toBeNull()
  })
})

describe('CatalogTableDetail — Belongs to and Pairs well with', () => {
  it('links each parent package', async () => {
    mount(PATH, ok(table()))
    const heading = await screen.findByText('Belongs to')
    const section = heading.closest('section') as HTMLElement
    const link = within(section).getByRole('link', { name: /^Revenue Core/ })
    expect(link).toHaveAttribute('href', '/catalog/p/revenue-core')
  })

  it('links each related table', async () => {
    mount(PATH, ok(table()))
    expect(await screen.findByText('Pairs well with')).toBeInTheDocument()
    const link = await screen.findByRole('link', { name: /^customers/ })
    expect(link).toHaveAttribute('href', '/catalog/t/tbl2')
  })

  it('omits Pairs well with when the table has no related tables', async () => {
    mount(PATH, ok(table({ pairs_well_with: [] })))
    await screen.findByRole('heading', { name: 'orders' })
    expect(screen.queryByText('Pairs well with')).not.toBeInTheDocument()
  })
})

describe('CatalogTableDetail — Ask Agnes', () => {
  it('shows the Ask Agnes link when the user can chat', async () => {
    mount(PATH, ok(table()))
    const link = await screen.findByRole('link', { name: 'Ask Agnes' })
    expect(link.getAttribute('href')).toMatch(/^\/chat\?q=/)
  })

  it('hides the Ask Agnes link without chat access', async () => {
    mount(PATH, ok(table()), false)
    await screen.findByRole('heading', { name: 'orders' })
    expect(screen.queryByRole('link', { name: 'Ask Agnes' })).not.toBeInTheDocument()
  })
})

describe('CatalogTableDetail — Preview data', () => {
  it('opens the sample preview modal and renders returned rows', async () => {
    mount(PATH, ok(table()))
    await screen.findByRole('heading', { name: 'orders' })
    handlers.set('GET /api/v2/sample/tbl1', () =>
      json({ rows: [{ order_id: '1', customer_email: 'a@b.com' }] }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview data' }))
    expect(await screen.findByText('Sample data — orders')).toBeInTheDocument()
    expect(await screen.findByRole('columnheader', { name: 'order_id' })).toBeInTheDocument()
  })

  it('closes the sample preview on Escape', async () => {
    mount(PATH, ok(table()))
    await screen.findByRole('heading', { name: 'orders' })
    handlers.set('GET /api/v2/sample/tbl1', () => json({ rows: [] }))
    fireEvent.click(screen.getByRole('button', { name: 'Preview data' }))
    expect(await screen.findByText('Sample data — orders')).toBeInTheDocument()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByText('Sample data — orders')).not.toBeInTheDocument()
  })

  it('shows a readable message for an object-shaped error detail', async () => {
    mount(PATH, ok(table()))
    await screen.findByRole('heading', { name: 'orders' })
    handlers.set('GET /api/v2/sample/tbl1', () =>
      json({ detail: { reason: 'policy_identity_unresolvable' } }, 403),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview data' }))
    expect(await screen.findByText('policy_identity_unresolvable')).toBeInTheDocument()
  })

  it('links to the connect page a passthrough refusal names', async () => {
    mount(PATH, ok(table()))
    await screen.findByRole('heading', { name: 'orders' })
    handlers.set('GET /api/v2/sample/tbl1', () =>
      json(
        {
          detail: {
            reason: 'credential_missing',
            hint: 'Connect your BigQuery account first.',
            connect_url: 'https://agnes.example.com/api/source-credentials/bigquery/connect',
          },
        },
        403,
      ),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview data' }))
    expect(await screen.findByText(/Connect your BigQuery account first\./)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Connect' })).toHaveAttribute(
      'href',
      'https://agnes.example.com/api/source-credentials/bigquery/connect',
    )
  })

  it('renders no link for a connect_url that is not http(s)', async () => {
    mount(PATH, ok(table()))
    await screen.findByRole('heading', { name: 'orders' })
    handlers.set('GET /api/v2/sample/tbl1', () =>
      json({ detail: { reason: 'credential_missing', connect_url: 'javascript:alert(1)' } }, 403),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview data' }))
    expect(await screen.findByText('credential_missing')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Connect' })).not.toBeInTheDocument()
  })

  it('falls back to a readable server reason when the error detail carries no text', async () => {
    mount(PATH, ok(table()))
    await screen.findByRole('heading', { name: 'orders' })
    handlers.set('GET /api/v2/sample/tbl1', () => json({ detail: { code: 7 } }, 500))
    fireEvent.click(screen.getByRole('button', { name: 'Preview data' }))
    expect(
      await screen.findByText(/Couldn't load the sample\. Something went wrong on the server\./),
    ).toBeInTheDocument()
  })
})
