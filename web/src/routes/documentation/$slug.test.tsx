import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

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
  document.title = ''
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const handler =
      handlers.get(`${req.method} ${url.pathname}${url.search}`) ??
      handlers.get(`${req.method} ${url.pathname}`)
    if (!handler)
      return json({ detail: `unhandled ${req.method} ${url.pathname}${url.search}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const ENTRY = (slug: string, title: string, section: string) => ({
  slug,
  title,
  summary: `${title} summary.`,
  section,
  audience: 'analyst',
  url: `http://localhost/documentation/${slug}`,
  score: null,
  snippet: null,
})
const PAGES = [
  ENTRY('quickstart', 'Quickstart', 'Getting started'),
  ENTRY('syncing-data', 'Syncing data', 'Working with data'),
]
const QUICKSTART_PAGE = {
  ...PAGES[0],
  markdown: '## Install\n\nRun `agnes init`.\n\n## Next steps\n\nPull some data.',
  headings: [],
}

function mount(overrides: Record<string, Handler> = {}, slug = 'quickstart') {
  handlers.set('GET /api/documentation?limit=100', () =>
    json({ query: null, pages: PAGES, count: 2 }),
  )
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const route = `/documentation/${slug}`
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Acme Data Analyst', brand_short: 'Acme' },
    route,
    routes: [{ path: '/documentation/{slug}', spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [route] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('/documentation/{slug}', () => {
  it('renders the page: eyebrow, title, summary and Markdown body with permalinked headings', async () => {
    mount({ 'GET /api/documentation/quickstart': () => json(QUICKSTART_PAGE) })
    expect(await screen.findByRole('heading', { level: 1, name: 'Quickstart' })).toBeTruthy()
    expect(screen.getByText('Documentation · Getting started')).toBeTruthy()
    expect(screen.getByText('Quickstart summary.')).toBeTruthy()
    const back = screen.getByText('All documentation', { selector: '.page-header__back' })
    expect(back.closest('a')?.getAttribute('href')).toBe('/documentation')
    const install = screen.getByRole('heading', { level: 2, name: 'Install' })
    expect(install.id).toBe('install')
    expect(screen.getByText('agnes init').tagName).toBe('CODE')
  })

  it('lists every page in the sibling nav and marks the current one', async () => {
    mount({ 'GET /api/documentation/quickstart': () => json(QUICKSTART_PAGE) })
    const nav = await screen.findByRole('navigation', { name: 'Documentation pages' })
    await within(nav).findByRole('link', { name: 'Syncing data' })
    expect(within(nav).getByRole('link', { name: 'All documentation' }).getAttribute('href')).toBe(
      '/documentation',
    )
    expect(within(nav).getByRole('link', { name: 'Quickstart' }).getAttribute('aria-current')).toBe(
      'page',
    )
    expect(
      within(nav).getByRole('link', { name: 'Syncing data' }).getAttribute('aria-current'),
    ).toBeNull()
  })

  it('names the instance in the footer and in the document title', async () => {
    mount({ 'GET /api/documentation/quickstart': () => json(QUICKSTART_PAGE) })
    expect(await screen.findByText(/Ask Acme in/)).toBeTruthy()
    expect(screen.getByRole('link', { name: 'search all pages' }).getAttribute('href')).toBe(
      '/documentation',
    )
    expect(document.title).toBe('Quickstart — Acme Data Analyst documentation')
  })

  it('shows not-found for an unknown slug', async () => {
    mount(
      {
        'GET /api/documentation/nope': () => json({ detail: 'Documentation page not found' }, 404),
      },
      'nope',
    )
    expect(await screen.findByText('Documentation page not found.')).toBeTruthy()
  })

  it('shows a failure for a server error', async () => {
    mount({ 'GET /api/documentation/quickstart': () => json({ detail: 'boom' }, 500) })
    expect(await screen.findByText('Failed to load this page.')).toBeTruthy()
  })
})
