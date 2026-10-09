import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

const STATE = 'abcdefghijklmnopqrstuvwx'
const assign = vi.fn()
let authorize: Mock<(req: Request) => Promise<Response>>

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  assign.mockReset()
  authorize = vi.fn(async (req: Request) => {
    const body = (await req.json()) as { port: number; state: string }
    return json({
      redirect_url: `http://127.0.0.1:${body.port}/callback?code=c&state=${body.state}`,
    })
  })
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    if (req.method === 'POST' && url.pathname === '/cli/auth/start') return authorize(req)
    return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
  })
  vi.stubGlobal('location', { ...window.location, assign })
})
afterEach(() => vi.unstubAllGlobals())

function mount(search: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Acme Data Analyst', brand_short: 'Acme' },
    route: '/cli/auth/start',
    routes: [{ path: '/cli/auth/start', spa: true }],
  }
  const router = createAppRouter(
    bootstrap,
    api,
    createMemoryHistory({ initialEntries: [`/cli/auth/start${search}`] }),
  )
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('/cli/auth/start', () => {
  it('names the instance and the account the CLI will act as', async () => {
    mount(`?port=54321&state=${STATE}`)
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Authorize the Acme Data Analyst CLI' }),
    ).toBeTruthy()
    expect(screen.getByText('Acme Analyst')).toBeTruthy()
    expect(screen.getByText('ada@example.com')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Cancel' }).getAttribute('href')).toBe('/')
  })

  it('sends the browser to the loopback URL the server returns', async () => {
    mount(`?port=54321&state=${STATE}`)
    fireEvent.click(await screen.findByRole('button', { name: 'Authorize' }))
    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith(`http://127.0.0.1:54321/callback?code=c&state=${STATE}`),
    )
    expect(authorize).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['a privileged port', `?port=80&state=${STATE}`],
    ['a short state', '?port=54321&state=short'],
    ['no parameters', ''],
  ])('refuses %s without calling the server', async (_case, search) => {
    mount(search)
    expect(await screen.findByText(/This sign-in link is invalid/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Authorize' })).toBeNull()
    expect(authorize).not.toHaveBeenCalled()
  })
})
