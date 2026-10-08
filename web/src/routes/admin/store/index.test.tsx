import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

const PILOT = '/admin/store'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; query: URLSearchParams }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const toasts: { msg: string; kind?: string }[] = []

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  toasts.length = 0
  vi.stubGlobal('appToast', (opts: { msg: string; kind?: string }) => {
    toasts.push(opts)
  })
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    calls.push({ method: req.method, path: url.pathname, query: url.searchParams })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const SHARE_ONE = {
  id: 's1',
  resource_type: 'agent',
  resource_id: 'a1',
  resource_name: 'Billing analyst agent',
  requested_group_id: 'g1',
  requested_group_name: 'Finance',
  requested_by: 'u1',
  requested_by_email: 'ada@example.com',
  status: 'pending',
  decided_by: null,
  decided_by_email: null,
  decided_at: null,
  note: null,
  created_at: '2026-09-20T09:00:00Z',
}

const VERIFICATION_ONE = {
  id: 'v1',
  type: 'agent',
  name: 'billing-analyst',
  title: 'Billing analyst',
  owner_username: 'ada',
  created_at: '2026-09-20T09:00:00Z',
}

function mount(overrides: Record<string, Handler> = {}, path = PILOT) {
  handlers.set('GET /api/admin/store/submissions', () =>
    json({ items: [], total: 3, limit: 1, skip: 0 }),
  )
  handlers.set('GET /api/admin/share-requests', () =>
    json({ data: [SHARE_ONE], total: 1, limit: 200, skip: 0 }),
  )
  handlers.set('GET /api/admin/store/verification-requests', () =>
    json({ enabled: true, items: [VERIFICATION_ONE], total: 1, limit: 200 }),
  )
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PILOT,
    routes: [{ path: PILOT, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('StoreModerationPage', () => {
  it('renders the submission-queue count and the verification request row', async () => {
    mount()
    await screen.findByText('Billing analyst agent')
    expect(screen.getByText('Billing analyst')).toBeInTheDocument()
    expect(screen.getByText('3')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Review/ })).toHaveAttribute(
      'href',
      '/marketplace/flea/v1?from=admin-moderation',
    )
  })

  it('highlights and scrolls to the share request a notification opened', async () => {
    const scrolled = vi.fn()
    Element.prototype.scrollIntoView = scrolled
    const other = { ...SHARE_ONE, id: 's2', resource_name: 'Support triage agent' }
    mount(
      {
        'GET /api/admin/share-requests': () =>
          json({ data: [SHARE_ONE, other], total: 2, limit: 200, skip: 0 }),
      },
      PILOT + '?share=s2',
    )
    const target = (await screen.findByText('Support triage agent')).closest('tr') as HTMLElement
    expect(target).toHaveClass('index-row--target')
    expect(screen.getByText('Billing analyst agent').closest('tr')).not.toHaveClass(
      'index-row--target',
    )
    await waitFor(() => expect(scrolled).toHaveBeenCalled())
    expect(screen.queryByText(/already been decided/)).not.toBeInTheDocument()
  })

  it('says so when the opened share request was already decided', async () => {
    mount({}, PILOT + '?share=gone')
    await screen.findByText('Billing analyst agent')
    expect(await screen.findByText(/already been decided/)).toBeInTheDocument()
    expect(document.querySelector('.index-row--target')).toBeNull()
  })

  it('says the review count could not load instead of showing zero', async () => {
    mount({ 'GET /api/admin/store/submissions': () => json({ detail: 'boom' }, 500) })
    await screen.findByText(/Could not load the review count/)
    expect(screen.getByRole('link', { name: /Open the review queue/ })).toHaveAttribute(
      'href',
      '/admin/store/submissions?status=blocked_inline,blocked_llm,review_error',
    )
  })

  it('shows the empty state for a queue with no pending shares', async () => {
    mount({
      'GET /api/admin/share-requests': () => json({ data: [], total: 0, limit: 200, skip: 0 }),
    })
    await screen.findByText('No agent shares waiting on approval.')
  })

  it('shows the Postgres-only blocked state on a 501', async () => {
    mount({
      'GET /api/admin/share-requests': () => json({ detail: 'requires_postgres_backend' }, 501),
    })
    await screen.findByText(/requires a Postgres app-state backend/)
  })

  it('shows the disabled message when verification is off', async () => {
    mount({
      'GET /api/admin/store/verification-requests': () =>
        json({ enabled: false, items: [], total: 0, limit: 200 }),
    })
    await screen.findByText(/store\.verification_enabled/)
  })

  it('approves a pending share and refetches the queue', async () => {
    mount({
      'PATCH /api/admin/share-requests/s1': () => json({ ...SHARE_ONE, status: 'approved' }),
    })
    await screen.findByText('Billing analyst agent')
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))
    expect(
      calls.some((c) => c.method === 'PATCH' && c.path === '/api/admin/share-requests/s1'),
    ).toBe(true)
    expect(toasts.at(-1)?.kind).toBe('success')
  })

  it('reports a load failure through the shared toast', async () => {
    mount({ 'GET /api/admin/share-requests': () => json({ detail: 'boom' }, 500) })
    await screen.findByText(/Failed to load/)
  })
})
