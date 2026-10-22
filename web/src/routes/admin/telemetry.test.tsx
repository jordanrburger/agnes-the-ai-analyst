import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PAGE = '/admin/telemetry'
let quietStatus = 200

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    if (url.pathname === '/api/admin/telemetry/kpis')
      return json({
        distinct_tools: 0,
        distinct_users: 0,
        error_rate: 0,
        errors: 0,
        events_total: 0,
        window_minutes: 10080,
      })
    if (url.pathname === '/api/admin/telemetry/quiet')
      return quietStatus === 200
        ? json({
            quiet_after_hours: 24,
            token_holders: 3,
            members: [
              {
                user_id: 'u1',
                email: 'dana@example.com',
                name: 'Dana Novak',
                token_minted_at: '2026-09-01T08:00:00Z',
                last_received_at: null,
                last_cli_use_at: '2026-10-22T08:00:00Z',
                last_upload_at: '2026-10-22T09:00:00Z',
              },
            ],
          })
        : json({ detail: { code: 'quiet_telemetry_disabled' } }, 404)
    return json({ detail: 'unhandled' }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PAGE] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

it('shows the quiet section when the server answers', async () => {
  quietStatus = 200
  mount()
  expect(await screen.findByText('Telemetry gone quiet')).toBeTruthy()
  expect(await screen.findByText('Dana Novak')).toBeTruthy()
  expect(screen.getByText('dana@example.com')).toBeTruthy()
  expect(screen.getByText('Never')).toBeTruthy()
  expect(screen.getByRole('link', { name: /Dana Novak/ }).getAttribute('href')).toBe(
    '/admin/users/u1',
  )
})

it('hides the section when the switch is off', async () => {
  quietStatus = 404
  mount()
  expect(await screen.findByText('This window')).toBeTruthy()
  await new Promise((resolve) => setTimeout(resolve, 200))
  expect(screen.queryByText('Telemetry gone quiet')).toBeNull()
})
