import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PAGE = '/settings/profile'
const saved: unknown[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  saved.length = 0
  let name = 'Ada'
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const path = new URL(req.url).pathname
    if (req.method === 'PATCH' && path === '/api/me/display-name') {
      const body = (await req.json()) as { name: string }
      saved.push(body)
      name = body.name
      return json({ status: 'ok', name })
    }
    if (req.method === 'GET' && path === '/api/me/profile')
      return json({
        account: {
          id: '1',
          email: 'ada@example.com',
          name,
          active: true,
          created_at: '2026-10-01T09:00:00Z',
          has_password: false,
          can_change_password: false,
        },
        memberships: [],
        is_admin: false,
      })
    return json({ detail: `unhandled ${req.method} ${path}` }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
  }
  const router = createAppRouter(
    bootstrap,
    createApiClient('csrf-test', 'http://localhost'),
    createMemoryHistory({ initialEntries: [PAGE] }),
  )
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

it('saves the display name that was typed', async () => {
  mount()
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Edit' }))
  const input = await screen.findByLabelText('Display name')
  await user.clear(input)
  await user.type(input, 'Ada Lovelace')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(saved).toEqual([{ name: 'Ada Lovelace' }]))
})
