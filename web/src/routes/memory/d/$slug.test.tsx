import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

const PAGE = '/memory/d/ops'
const API = '/api/memory/domains/ops'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; search: string }[] = []

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const domain = (over: Record<string, unknown> = {}) => ({
  id: 'dom_1',
  slug: 'ops',
  name: 'Ops',
  description: 'How we run things.',
  requirement: 'available',
  in_stack: false,
  in_stack_is_local: true,
  items: [
    { id: 'm1', title: 'On-call', content: 'Rotate weekly.', revision: 3, disputed: true },
    { id: 'm2', title: null, content: 'No title here.', disputed: false },
  ],
  ...over,
})

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const target = typeof input === 'string' ? new URL(input, 'http://localhost').href : input
    const req = new Request(target, init ? { ...init, signal: undefined } : init)
    const url = new URL(req.url)
    calls.push({ method: req.method, path: url.pathname, search: url.search })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const mount = (overrides: Record<string, Handler> = {}, entry = PAGE) => {
  handlers.set(`GET ${API}`, () => json(domain()))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false, can_chat: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/memory/d/{slug}',
    routes: [
      {
        path: '/memory/d/{slug}',
        spa: true,
        detail_back: { href: '/knowledge?tab=memory', label: 'Memory' },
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

describe('/memory/d/{slug}', () => {
  it('shows the items, the availability and the server back link', async () => {
    mount()
    expect(await screen.findByRole('heading', { name: 'Ops' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Memory' })).toHaveAttribute(
      'href',
      '/knowledge?tab=memory',
    )
    expect(screen.getByText('On-call')).toBeInTheDocument()
    expect(screen.getByText('Disputed')).toBeInTheDocument()
    expect(screen.getByText('Revision 3')).toBeInTheDocument()
    expect(screen.getByText('Untitled')).toBeInTheDocument()
    expect(screen.getByText('Not downloaded')).toBeInTheDocument()
    expect(calls.find((c) => c.path === API)?.search).toBe('?source=direct')
  })

  it('goes back to the Library when opened from it', async () => {
    mount({}, `${PAGE}?source=library`)
    await screen.findByRole('heading', { name: 'Ops' })
    expect(screen.getByRole('link', { name: 'Back to library' })).toHaveAttribute(
      'href',
      '/library',
    )
  })

  it('keeps a local copy', async () => {
    const user = userEvent.setup()
    mount({ 'POST /api/stack/subscribe': () => json({ ok: true }) })
    await user.click(await screen.findByRole('button', { name: 'Keep a local copy' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
  })

  it('says it always travels when it is set to Automatic', async () => {
    mount({ [`GET ${API}`]: () => json(domain({ requirement: 'required', in_stack: true })) })
    expect(await screen.findByText('Automatic — always downloaded')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Keep a local copy' })).not.toBeInTheDocument()
  })

  it('shows the not-found state for a 404', async () => {
    mount({ [`GET ${API}`]: () => json({ detail: 'memory_domain_not_found' }, 404) })
    expect(await screen.findByText('This memory domain no longer exists.')).toBeInTheDocument()
  })
})
