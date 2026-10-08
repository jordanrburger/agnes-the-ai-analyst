import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PILOT = '/me/memory-mining'
const CONSENT = '/api/studio/memory-mining/consent'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown; csrf: string | null }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const text = await req.clone().text()
    calls.push({
      method: req.method,
      path: url.pathname,
      body: text ? JSON.parse(text) : null,
      csrf: req.headers.get('X-CSRF-Token'),
    })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set(`GET ${CONSENT}`, () => json({ opted_in: false }))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PILOT,
    routes: [{ path: PILOT, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PILOT] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('MemoryMiningPage', () => {
  it('renders the current consent as an unchecked toggle', async () => {
    mount()
    expect(await screen.findByRole('heading', { name: 'Memory mining' })).toBeInTheDocument()
    expect(await screen.findByRole('switch', { name: /Allow memory mining/ })).not.toBeChecked()
  })

  it('saves an opt-in with the CSRF token and confirms it', async () => {
    const user = userEvent.setup()
    mount({ [`POST ${CONSENT}`]: () => json({ opted_in: true }) })
    await user.click(await screen.findByRole('switch', { name: /Allow memory mining/ }))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Opted in to memory mining')).toBeInTheDocument()
    const post = calls.find((c) => c.method === 'POST' && c.path === CONSENT)
    expect(post?.body).toEqual({ opt_in: true })
    expect(post?.csrf).toBe('csrf-test')
    expect(screen.getByRole('switch', { name: /Allow memory mining/ })).toBeChecked()
  })

  it('keeps the toggle and shows the error when saving fails', async () => {
    const user = userEvent.setup()
    mount({ [`POST ${CONSENT}`]: () => json({ detail: 'Consent store unavailable' }, 503) })
    await user.click(await screen.findByRole('switch', { name: /Allow memory mining/ }))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Consent store unavailable')).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getByRole('switch', { name: /Allow memory mining/ })).toBeChecked(),
    )
  })

  it('shows the failed state when consent cannot be loaded', async () => {
    mount({ [`GET ${CONSENT}`]: () => json({ detail: 'nope' }, 500) })
    expect(await screen.findByText('Failed to load consent')).toBeInTheDocument()
  })
})
