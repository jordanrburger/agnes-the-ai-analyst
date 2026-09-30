import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../api/client'
import type { Bootstrap } from '../bootstrap'
import { createAppRouter } from '../router'

const PILOT = '/documentation'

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
    const handler =
      handlers.get(`${req.method} ${url.pathname}${url.search}`) ??
      handlers.get(`${req.method} ${url.pathname}`)
    if (!handler)
      return json({ detail: `unhandled ${req.method} ${url.pathname}${url.search}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const QUICKSTART = {
  slug: 'quickstart',
  title: 'Quickstart',
  summary: 'Get set up in ten minutes.',
  section: 'Getting started',
  audience: 'analyst',
  url: 'http://localhost/documentation/quickstart',
  score: null,
  snippet: null,
}
const SYNCING = {
  slug: 'syncing-data',
  title: 'Syncing data',
  summary: 'How agnes pull works.',
  section: 'Working with data',
  audience: 'analyst',
  url: 'http://localhost/documentation/syncing-data',
  score: null,
  snippet: null,
}
const PAGES = [QUICKSTART, SYNCING]

function mount(overrides: Record<string, Handler> = {}, entry: string = PILOT) {
  handlers.set('GET /api/documentation?limit=100', () =>
    json({ query: null, pages: PAGES, count: 2 }),
  )
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Acme Data Analyst', brand_short: 'Acme' },
    route: PILOT,
    routes: [{ path: PILOT, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  const result = render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return { router, ...result }
}

describe('DocumentationRoute', () => {
  it('groups pages by section, like the legacy page', async () => {
    mount()
    await screen.findByText('Quickstart')
    expect(screen.getByText('Getting started')).toBeInTheDocument()
    expect(screen.getByText('Working with data')).toBeInTheDocument()
    expect(screen.getByText('Get set up in ten minutes.')).toBeInTheDocument()
  })

  it('mentions the short instance brand in the subtitle', async () => {
    mount()
    await screen.findByText('Quickstart')
    expect(screen.getByText(/How to get the most out of Acme —/)).toBeInTheDocument()
  })

  it('searches and shows ranked results with a snippet', async () => {
    mount({
      'GET /api/documentation?q=pull&limit=100': () =>
        json({
          query: 'pull',
          count: 1,
          pages: [{ ...SYNCING, score: 5, snippet: 'agnes pull downloads changed parquets.' }],
        }),
    })
    await screen.findByText('Quickstart')
    await userEvent.type(screen.getByLabelText('Search the documentation'), 'pull')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    await screen.findByText('1 result for “pull”')
    expect(screen.getByText('agnes pull downloads changed parquets.')).toBeInTheDocument()
  })

  it('shows the nothing-matched empty state, like the legacy page', async () => {
    mount({
      'GET /api/documentation?q=zzz&limit=100': () => json({ query: 'zzz', count: 0, pages: [] }),
    })
    await screen.findByText('Quickstart')
    await userEvent.type(screen.getByLabelText('Search the documentation'), 'zzz')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    await screen.findByText(/Nothing matched/)
    expect(screen.getByRole('link', { name: 'browse every page' })).toHaveAttribute(
      'href',
      '/documentation',
    )
    expect(screen.getByText(/ask Acme in/)).toBeInTheDocument()
  })

  it('links each card to its page, like the legacy page', async () => {
    mount()
    await screen.findByText('Quickstart')
    expect(screen.getByRole('link', { name: /Quickstart/ })).toHaveAttribute(
      'href',
      '/documentation/quickstart',
    )
  })

  it('lands on the same results as the Jinja page from a bookmarked ?q=', async () => {
    mount(
      {
        'GET /api/documentation?q=pull&limit=100': () =>
          json({
            query: 'pull',
            count: 1,
            pages: [{ ...SYNCING, score: 5, snippet: 'agnes pull downloads changed parquets.' }],
          }),
      },
      `${PILOT}?q=pull`,
    )
    expect(await screen.findByText('1 result for “pull”')).toBeInTheDocument()
    expect(screen.getByLabelText('Search the documentation')).toHaveValue('pull')
  })

  it('writes the typed term back into the URL as ?q=, like tokens.tsx / store/lint.tsx read it', async () => {
    const { router } = mount({
      'GET /api/documentation?q=sync&limit=100': () => json({ query: 'sync', count: 0, pages: [] }),
    })
    await screen.findByText('Quickstart')
    await userEvent.type(screen.getByLabelText('Search the documentation'), 'sync')
    await waitFor(() => expect(router.state.location.search).toEqual({ q: 'sync' }))
  })

  it('clears ?q= from the URL once the box is cleared back to empty', async () => {
    const { router } = mount(
      {
        'GET /api/documentation?q=pull&limit=100': () =>
          json({
            query: 'pull',
            count: 1,
            pages: [{ ...SYNCING, score: 5, snippet: 'agnes pull downloads changed parquets.' }],
          }),
      },
      `${PILOT}?q=pull`,
    )
    await screen.findByText('1 result for “pull”')
    await userEvent.clear(screen.getByLabelText('Search the documentation'))
    await waitFor(() => expect(router.state.location.search).toEqual({}))
  })
})
