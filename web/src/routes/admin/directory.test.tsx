import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PATH = '/admin/directory'

const SOURCE = {
  source: 'hr',
  generated_at: '2026-11-13T10:00:00Z',
  imported_at: '2026-11-13T10:00:00Z',
  imported_by: null,
  row_count: 4,
  matched_count: 4,
  unmatched_count: 0,
  kind: 'import',
  rank: 1,
  version: 1,
  stale: false,
}

const OTHER = { ...SOURCE, source: 'lms', rank: 2 }

const CORRECTIONS = { data: [], has_more: false, next_cursor: null, open_count: 0, total: 0 }

const DIFFERENCE = {
  person_id: 'p1',
  email: 'ana@example.com',
  field: 'title',
  admin_value: 'Lead',
  source_value: 'Analyst',
  source: 'hr',
}

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  handlers.set('GET /api/admin/directory/sources', () => json({ sources: [SOURCE, OTHER] }))
  handlers.set('GET /api/admin/directory/corrections', () => json(CORRECTIONS))
  handlers.set('GET /api/admin/directory/orphans', () => json({ data: [], has_more: false }))
  handlers.set('GET /api/admin/directory/differences', () =>
    json({ data: [DIFFERENCE], has_more: false }),
  )
  handlers.set('GET /api/admin/directory/sync', () =>
    json({ detail: { error: 'directory_sync_unavailable' } }, 409),
  )
  handlers.set('GET /api/admin/directory/unmatched', () => json({ detail: 'Not Found' }, 404))
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const raw = input instanceof Request ? input.url : String(input)
    const url = new URL(raw, 'http://localhost')
    const req = new Request(url, input instanceof Request ? input : init)
    const text = await req.clone().text()
    const method = req.method
    calls.push({ method, path: url.pathname, body: text ? JSON.parse(text) : null })
    const handler = handlers.get(`${method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${method} ${url.pathname}` }, 500)
    return handler(req)
  })
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function mount(url = PATH) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PATH,
    routes: [{ path: PATH, spa: true }],
    flags: { guards: { people: true, directory: true }, not_found: [], access: {} },
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [url] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('Admin → Directory tabs', () => {
  it('shows Sources and Review but no Sync tab while sync answers 409', async () => {
    mount()
    expect(await screen.findByRole('tab', { name: 'Sources' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Review' })).toBeInTheDocument()
    await waitFor(() =>
      expect(calls.some((call) => call.path === '/api/admin/directory/sync')).toBe(true),
    )
    await new Promise((resolve) => setTimeout(resolve, 100))
    expect(screen.queryByRole('tab', { name: 'Sync' })).toBeNull()
  })

  it('shows the Sync tab once sync answers', async () => {
    handlers.set('GET /api/admin/directory/sync', () =>
      json({
        providers: [
          {
            provider: 'okta',
            source: 'sync:okta',
            label: 'Okta',
            configured: true,
            scope: 'ok',
            missing_scope: null,
            hint: null,
            last_run_at: '2026-11-14T08:00:00Z',
            last_success_at: '2026-11-14T08:00:00Z',
            last_error: null,
            last_error_at: null,
            counts: { people: 3, stale: 0, owned: 0, filled: 0, shadowed: 0 },
          },
        ],
      }),
    )
    mount(`${PATH}?tab=sync`)
    expect(await screen.findByRole('tab', { name: 'Sync' })).toBeInTheDocument()
    expect(await screen.findByText('Okta')).toBeInTheDocument()
  })

  it('moves a source down with the order controls', async () => {
    handlers.set('PATCH /api/admin/directory/sources/hr', () => json({ sources: [OTHER, SOURCE] }))
    mount()
    await userEvent.click(await screen.findByRole('button', { name: 'Move hr down' }))
    await waitFor(() =>
      expect(calls.find((call) => call.method === 'PATCH')?.body).toEqual({ rank: 2 }),
    )
  })

  it('lists what differs from the sources on Review, releases an edit and hides Unmatched on a 404', async () => {
    handlers.set('DELETE /api/admin/directory/people/ana%40example.com/edits/title', () => json({}))
    mount(`${PATH}?tab=review`)
    expect(await screen.findByText('ana@example.com')).toBeInTheDocument()
    expect(screen.getByText('Differs from source')).toBeInTheDocument()
    await waitFor(() =>
      expect(calls.some((call) => call.path === '/api/admin/directory/unmatched')).toBe(true),
    )
    expect(screen.queryByText('Unmatched')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Release' }))
    await waitFor(() => expect(calls.some((call) => call.method === 'DELETE')).toBe(true))
  })

  it('shows Unmatched with its Link buttons once the endpoint answers', async () => {
    handlers.set('GET /api/admin/directory/unmatched', () =>
      json({
        data: [
          {
            person_id: 'p2',
            email: 'bo@example.com',
            candidates: [{ user_id: 'u9', email: 'bo2@example.com', name: 'Bo' }],
          },
        ],
        has_more: false,
      }),
    )
    handlers.set('POST /api/admin/directory/people/p2/link', () => json({}))
    mount(`${PATH}?tab=review`)
    await userEvent.click(await screen.findByRole('button', { name: 'Link to Bo' }))
    await waitFor(() =>
      expect(calls.find((call) => call.path.endsWith('/link'))?.body).toEqual({ user_id: 'u9' }),
    )
  })
})
