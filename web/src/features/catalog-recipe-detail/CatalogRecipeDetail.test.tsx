import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, within } from '@testing-library/react'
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

describe('CatalogRecipeDetail — Touches tables', () => {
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
})

describe('CatalogRecipeDetail — usage hint', () => {
  it('leaves chat out of the usage hint when the user cannot chat', async () => {
    mount(PATH, ok(recipe()), { canChat: false })
    expect(
      await screen.findByText(/adjust the date range and filters to your question\.$/),
    ).toBeInTheDocument()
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
