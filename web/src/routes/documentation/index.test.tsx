import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import { handoff } from '../__root'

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
  handlers.set('GET /api/documentation?limit=200', () =>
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
    route: new URL(entry, 'http://localhost').pathname,
    routes: [
      { path: PILOT, spa: true },
      { path: '/documentation/api', spa: true },
    ],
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
      'GET /api/documentation?q=pull&limit=50': () =>
        json({
          query: 'pull',
          count: 1,
          pages: [{ ...SYNCING, score: 5, snippet: 'agnes pull downloads changed parquets.' }],
        }),
    })
    await screen.findByText('Quickstart')
    await userEvent.type(screen.getByLabelText('Search the documentation'), 'pull')
    await screen.findByText('1 result for “pull”')
    expect(screen.getByText('agnes pull downloads changed parquets.')).toBeInTheDocument()
  })

  it('shows the nothing-matched empty state, like the legacy page', async () => {
    mount({
      'GET /api/documentation?q=zzz&limit=50': () => json({ query: 'zzz', count: 0, pages: [] }),
    })
    await screen.findByText('Quickstart')
    await userEvent.type(screen.getByLabelText('Search the documentation'), 'zzz')
    await screen.findByText(/Nothing matched/)
    expect(screen.getByRole('button', { name: 'Clear search and filters' })).toBeInTheDocument()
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

  it('opens the page when anywhere on its card is clicked', async () => {
    const user = userEvent.setup()
    const go = vi.spyOn(handoff, 'go').mockImplementation(() => undefined)
    mount()
    const card = (await screen.findByText('Quickstart')).closest('.index-card--activatable')
    expect(card).not.toBeNull()
    await user.click(card as HTMLElement)
    expect(go).toHaveBeenCalledWith('/documentation/quickstart')
    go.mockRestore()
  })

  it('lands on the same results as the Jinja page from a bookmarked ?q=', async () => {
    mount(
      {
        'GET /api/documentation?q=pull&limit=50': () =>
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

  it('searches a digits-only ?q= typed into the address', async () => {
    let searched = false
    mount(
      {
        'GET /api/documentation?q=2025&limit=50': () => {
          searched = true
          return json({ query: '2025', count: 1, pages: [{ ...SYNCING, score: 5, snippet: null }] })
        },
      },
      `${PILOT}?q=2025`,
    )
    expect(await screen.findByRole('link', { name: /Syncing data/ })).toBeInTheDocument()
    expect(searched).toBe(true)
    expect(screen.getByLabelText('Search the documentation')).toHaveValue('2025')
  })

  it('writes the term into ?q= as it is typed', async () => {
    const { router } = mount({
      'GET /api/documentation?q=sync&limit=50': () => json({ query: 'sync', count: 0, pages: [] }),
    })
    await screen.findByText('Quickstart')
    await userEvent.type(screen.getByLabelText('Search the documentation'), 'sync')
    await waitFor(() => expect(router.state.location.search).toEqual({ q: 'sync' }))
  })

  it('keeps the box while an unmatched search is replaced', async () => {
    let searchedPull = false
    mount(
      {
        'GET /api/documentation?q=zzz&limit=50': () => json({ query: 'zzz', count: 0, pages: [] }),
        'GET /api/documentation?q=pull&limit=50': () => {
          searchedPull = true
          return json({ query: 'pull', count: 1, pages: [{ ...SYNCING, score: 5, snippet: null }] })
        },
      },
      `${PILOT}?q=zzz`,
    )
    await waitFor(() =>
      expect(document.querySelector('[data-state-kind="nothing_found"]')).not.toBeNull(),
    )
    const box = screen.getByLabelText('Search the documentation')
    await userEvent.clear(box)
    await userEvent.type(box, 'pull')
    expect(screen.getByLabelText('Search the documentation')).toBe(box)
    expect(box).toHaveValue('pull')
    expect(await screen.findByRole('link', { name: /Syncing data/ })).toBeInTheDocument()
    expect(searchedPull).toBe(true)
  })

  it('goes back to browsing by section when the box is cleared', async () => {
    const { router } = mount(
      {
        'GET /api/documentation?q=pull&limit=50': () =>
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
    expect(await screen.findByText('Getting started')).toBeInTheDocument()
  })

  it('searches only the first 200 characters of a long ?q=, like the Jinja page', async () => {
    const long = `pull${' '.repeat(196)}zzz`
    mount(
      {
        [`GET /api/documentation?q=${encodeURIComponent(long.slice(0, 200))}&limit=50`]: () =>
          json({
            query: 'pull',
            count: 1,
            pages: [{ ...SYNCING, score: 5, snippet: 'agnes pull downloads changed parquets.' }],
          }),
      },
      `${PILOT}?q=${encodeURIComponent(long)}`,
    )
    expect(await screen.findByText(/1 result for/)).toBeInTheDocument()
    expect(screen.getByLabelText('Search the documentation')).toHaveValue(long.slice(0, 200))
  })

  it('writes at most 200 characters into ?q=, not counting leading spaces', async () => {
    const long = 'x'.repeat(230)
    const { router } = mount({
      [`GET /api/documentation?q=${long.slice(0, 200)}&limit=50`]: () =>
        json({ query: long.slice(0, 200), count: 0, pages: [] }),
    })
    await screen.findByText('Quickstart')
    await userEvent.click(screen.getByLabelText('Search the documentation'))
    await userEvent.paste(`    ${long}`)
    await waitFor(() => expect(router.state.location.search).toEqual({ q: long.slice(0, 200) }))
  })
})

describe('ApiReferenceRoute', () => {
  it('names the running version beside the interactive references, like the Jinja page', async () => {
    mount(
      {
        'GET /api/documentation/api-reference': () =>
          json({
            slug: 'api-reference',
            title: 'REST API reference',
            summary: 'Every endpoint.',
            section: 'Reference',
            audience: 'admin',
            markdown: '# REST API',
          }),
        'GET /api/version': () => json({ version: '2026.11.2', channel: 'stable' }),
      },
      '/documentation/api',
    )
    expect(await screen.findByText('2026.11.2', { exact: false })).toBeInTheDocument()
    expect(screen.getByText('Running version:')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Swagger UI' })).toHaveAttribute('href', '/docs')
  })
})
