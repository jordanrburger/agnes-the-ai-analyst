import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../../api/client'
import type { Bootstrap } from '../../../../bootstrap'
import { createAppRouter } from '../../../../router'

const PAGE = '/library/q3-reports/f/f1'
const API = '/api/library/collections/q3-reports/files/f1'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string }[] = []

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const fileBody = (over: Record<string, unknown> = {}) => ({
  collection_id: 'col_1',
  collection_slug: 'q3-reports',
  collection_name: 'Q3 reports',
  id: 'f1',
  filename: 'notes.md',
  file_type: 'md',
  size_label: '2.0 KB',
  created_at: '2026-10-01T10:00:00Z',
  processing_status: 'indexed',
  reingest_will_not_help: false,
  download_href: '/api/collections/col_1/files/f1/raw?download=true',
  download_label: 'Download',
  source_url: null,
  visibility: 'private',
  can_share: true,
  can_delete: true,
  publishable: true,
  public_links: true,
  graph_available: false,
  ...over,
})

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const target = typeof input === 'string' ? new URL(input, 'http://localhost').href : input
    const req = new Request(target, init ? { ...init, signal: undefined } : init)
    const url = new URL(req.url)
    calls.push({ method: req.method, path: url.pathname })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const mount = (overrides: Record<string, Handler> = {}, entry = PAGE) => {
  handlers.set(`GET ${API}`, () => json(fileBody()))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: true, can_chat: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/library/{slug}/f/{file_id}',
    routes: [
      {
        path: '/library/{slug}/f/{file_id}',
        spa: true,
        detail_back: { href: '/library?section=files', label: 'Library' },
      },
    ],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('/library/{slug}/f/{file_id}', () => {
  it('shows the file, its indexing, its sharing and its collection', async () => {
    mount()
    expect(await screen.findByRole('heading', { name: 'notes.md' })).toBeInTheDocument()
    const trail = screen.getByRole('navigation', { name: 'Breadcrumb' })
    expect(within(trail).getByRole('link', { name: /Q3 reports/ })).toHaveAttribute(
      'href',
      '/library/q3-reports',
    )
    expect(within(trail).getByRole('link', { name: 'Library' })).toHaveAttribute(
      'href',
      '/library?section=files&open=col_1',
    )
    expect(screen.getByText(/This file is indexed/)).toBeInTheDocument()
    expect(
      screen.getByRole('button', {
        name: 'Sharing: Private — only you can see this. Change who can see notes.md.',
      }),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Download' })).toHaveAttribute(
      'href',
      '/api/collections/col_1/files/f1/raw?download=true',
    )
  })

  it('puts the back arrow on the Library when the reader came from it', async () => {
    mount({}, `${PAGE}?from=library`)
    await screen.findByRole('heading', { name: 'notes.md' })
    const trail = screen.getByRole('navigation', { name: 'Breadcrumb' })
    expect(within(trail).getAllByRole('link')[0]).toHaveAttribute(
      'href',
      '/library?section=files&open=col_1',
    )
  })

  it('deletes the file after confirming', async () => {
    const user = userEvent.setup()
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign })
    mount({
      'DELETE /api/collections/col_1/files/f1': () => new Response(null, { status: 204 }),
    })
    await screen.findByRole('heading', { name: 'notes.md' })
    await user.click(screen.getByRole('button', { name: /More actions/ }))
    await user.click(await screen.findByRole('menuitem', { name: 'Delete file' }))
    const dialog = await screen.findByRole('dialog', { name: 'Delete “notes.md”?' })
    await user.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/library/q3-reports'))
  })

  it('shows the not-found state for a 404', async () => {
    mount({ [`GET ${API}`]: () => json({ detail: 'file_not_found' }, 404) })
    expect(await screen.findByText('This file no longer exists.')).toBeInTheDocument()
  })
})
