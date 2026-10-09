import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import type { RecipeDetail } from './types'

const PATH = '/catalog/r/weekly-revenue'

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
  Object.assign(navigator, {
    clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
  })
})
afterEach(() => vi.unstubAllGlobals())

const BASE_RECIPE: RecipeDetail = {
  id: 'rcp1',
  slug: 'weekly-revenue',
  title: 'Weekly Revenue',
  description: 'Revenue grouped by ISO week.',
  icon: null,
  color: '#336699',
  sql_template: 'SELECT week, SUM(amount) FROM orders GROUP BY 1',
  status: 'prod',
  related_tables: [{ id: 'tbl1', name: 'orders' }],
}

function recipe(overrides: Partial<RecipeDetail> = {}): RecipeDetail {
  return { ...BASE_RECIPE, ...overrides }
}

const ok =
  (r: RecipeDetail): Handler =>
  () =>
    json(r)
const failWith =
  (status: number): Handler =>
  () =>
    json({ detail: 'boom' }, status)

type MountOptions = {
  canChat?: boolean
  brandShort?: string
  detailBack?: { href: string; label: string }
}

function mount(
  path: string,
  respond: Handler,
  { canChat = true, brandShort, detailBack }: MountOptions = {},
) {
  handlers.set('GET /api/recipes/weekly-revenue/detail', respond)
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
    instance: { name: 'Agnes', brand: 'Agnes', brand_short: brandShort },
    route: path,
    routes: [{ path: PATH, spa: true, detail_back: detailBack }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('CatalogRecipeDetail — loading and error states', () => {
  it('shows the loading state before the recipe resolves', async () => {
    mount(PATH, () => new Promise(() => {}))
    expect(await screen.findByText('Loading recipe…')).toBeInTheDocument()
  })

  it('renders not-found for a 404', async () => {
    mount(PATH, failWith(404))
    expect(await screen.findByText('This recipe no longer exists.')).toBeInTheDocument()
  })

  it('renders failed for any other error status', async () => {
    mount(PATH, failWith(403))
    expect(await screen.findByText('Failed to load this recipe.')).toBeInTheDocument()
  })
})

describe('CatalogRecipeDetail — header', () => {
  it('renders the recipe title as the heading and the description as the subtitle', async () => {
    mount(PATH, ok(recipe()))
    expect(await screen.findByRole('heading', { name: 'Weekly Revenue' })).toBeInTheDocument()
    expect(screen.getByText('Revenue grouped by ISO week.')).toBeInTheDocument()
  })

  it('sets document.title in the "<title> — Recipe — <instance>" format', async () => {
    mount(PATH, ok(recipe()))
    await screen.findByRole('heading', { name: 'Weekly Revenue' })
    await waitFor(() => expect(document.title).toBe('Weekly Revenue — Recipe — Agnes'))
  })

  it('points the back link at the section the route declares', async () => {
    mount(PATH, ok(recipe()), {
      detailBack: { href: '/library?section=recipe', label: 'Library: Recipes' },
    })
    await screen.findByRole('heading', { name: 'Weekly Revenue' })
    const back = document.querySelector('.page-header__back')
    expect(back).toHaveAttribute('href', '/library?section=recipe')
    expect(back).toHaveTextContent('Library: Recipes')
  })

  it('falls back to the Library recipes section when the route declares no back link', async () => {
    mount(PATH, ok(recipe()))
    await screen.findByRole('heading', { name: 'Weekly Revenue' })
    const back = document.querySelector('.page-header__back')
    expect(back).toHaveAttribute('href', '/library?section=recipe')
    expect(back).toHaveTextContent('All recipes')
  })

  it('links "Adapt with Agnes" to a pre-filled chat question naming the recipe', async () => {
    mount(PATH, ok(recipe()))
    const link = await screen.findByRole('link', { name: 'Adapt with Agnes' })
    expect(link.getAttribute('href')).toContain(encodeURIComponent('Weekly Revenue'))
  })

  it('names the short brand in the Adapt link and the usage hint', async () => {
    mount(PATH, ok(recipe()), { brandShort: 'Ada' })
    expect(await screen.findByRole('link', { name: 'Adapt with Ada' })).toBeInTheDocument()
    expect(screen.getByText(/ask Ada to adapt it/)).toBeInTheDocument()
  })

  it('hides Adapt with Agnes when the user cannot chat, keeping Copy SQL', async () => {
    mount(PATH, ok(recipe()), { canChat: false })
    await screen.findByRole('heading', { name: 'Weekly Revenue' })
    expect(screen.queryByRole('link', { name: 'Adapt with Agnes' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Copy SQL/ })).toBeInTheDocument()
  })
})

describe('CatalogRecipeDetail — Query template', () => {
  it('renders the SQL template and copies it to the clipboard on click', async () => {
    mount(PATH, ok(recipe()))
    expect(
      await screen.findByText('SELECT week, SUM(amount) FROM orders GROUP BY 1'),
    ).toBeInTheDocument()
    const button = screen.getByRole('button', { name: /Copy SQL/ })
    fireEvent.click(button)
    await waitFor(() =>
      expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
        'SELECT week, SUM(amount) FROM orders GROUP BY 1',
      ),
    )
  })

  it('shows an empty state when no SQL template is authored', async () => {
    mount(PATH, ok(recipe({ sql_template: null })))
    expect(await screen.findByText(/This recipe has no SQL yet/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Copy SQL/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Adapt with/ })).not.toBeInTheDocument()
  })
})

describe('CatalogRecipeDetail — Touches tables', () => {
  it('links each related table', async () => {
    mount(PATH, ok(recipe()))
    const link = await screen.findByRole('link', { name: /^orders/ })
    expect(link).toHaveAttribute('href', '/catalog/t/tbl1')
  })

  it('opens a related table in a side panel with its docs', async () => {
    handlers.set('GET /api/catalog/tables/tbl1', () =>
      json({
        id: 'tbl1',
        name: 'orders',
        description: 'Signed orders.',
        query_mode: 'local',
        rows: 1200,
        size_bytes: 48_000_000,
        gotchas: [{ key: true, body: 'Amounts are in the order currency.' }],
        sample_questions: [],
        platforms: [],
        columns: [],
        pairs_well_with: [],
        parent_packages: [],
        things_to_know: '',
      }),
    )
    mount(PATH, ok(recipe()))
    fireEvent.click(await screen.findByRole('link', { name: /^orders/ }))
    const panel = await screen.findByRole('dialog')
    expect(await within(panel).findByText('Amounts are in the order currency.')).toBeInTheDocument()
    expect(within(panel).getByText('Signed orders.')).toBeInTheDocument()
    expect(within(panel).getByRole('link', { name: /Open table page/ })).toHaveAttribute(
      'href',
      '/catalog/t/tbl1',
    )
  })

  it('shows no table chips when no tables are linked', async () => {
    mount(PATH, ok(recipe({ related_tables: [] })))
    await screen.findByRole('heading', { name: 'Weekly Revenue' })
    expect(screen.queryByRole('list', { name: 'Tables this recipe uses' })).not.toBeInTheDocument()
  })
})

describe('CatalogRecipeDetail — empty states and usage hint', () => {
  it('shows the missing-SQL and missing-tables lines when empty', async () => {
    mount(PATH, ok(recipe({ related_tables: [], sql_template: null })))
    expect(await screen.findByText(/This recipe has no SQL yet/)).toBeInTheDocument()
    expect(screen.queryByText(/Copy the SQL/)).not.toBeInTheDocument()
    expect(screen.getByText(/An admin adds it when the recipe is ready\./)).toBeInTheDocument()
  })

  it('leaves chat out of the usage hint when the user cannot chat', async () => {
    mount(PATH, ok(recipe()), { canChat: false })
    expect(
      await screen.findByText(/adjust the date range and filters to your question\.$/),
    ).toBeInTheDocument()
  })

  it('renders the How to use it prose with the instance brand', async () => {
    mount(PATH, ok(recipe()))
    expect(await screen.findByText(/ask Agnes to adapt it\.$/)).toBeInTheDocument()
  })
})

describe('CatalogRecipeDetail — draft, owner and freshness', () => {
  it('marks a draft and shows owner and last update in the fact band', async () => {
    mount(
      PATH,
      ok(recipe({ status: 'draft', owner: 'Jane Doe', updated_at: '2026-10-01T10:00:00Z' })),
    )
    await screen.findByRole('heading', { name: 'Weekly Revenue' })
    expect(document.querySelector('.page-header__badges')).toHaveTextContent('Draft')
    const band = screen.getByLabelText('At a glance')
    expect(band).toHaveTextContent('Owner')
    expect(band).toHaveTextContent('Jane Doe')
    expect(band).toHaveTextContent('Updated')
  })
})

describe('CatalogRecipeDetail — status badge and facts', () => {
  it.each([
    ['poc', 'Proof of concept'],
    ['coming-soon', 'Coming soon'],
    ['draft', 'Draft'],
  ])('shows the %s status as the %s badge', async (status, label) => {
    mount(PATH, ok(recipe({ status })))
    await screen.findByRole('heading', { name: 'Weekly Revenue' })
    expect(document.querySelector('.page-header__badges')).toHaveTextContent(label)
  })

  it('shows no badge for a prod recipe and no Tables fact', async () => {
    mount(PATH, ok(recipe({ owner: 'Jane Doe', updated_at: '2026-10-01T10:00:00Z' })))
    await screen.findByRole('heading', { name: 'Weekly Revenue' })
    expect(document.querySelector('.page-header__badges')).toBeNull()
    expect(screen.getByLabelText('At a glance')).not.toHaveTextContent('Tables')
  })
})
