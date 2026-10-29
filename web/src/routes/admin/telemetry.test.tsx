import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PAGE = '/admin/telemetry'
let requested: string[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  requested = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    requested.push(url.pathname)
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
      return json({
        quiet_after_hours: 24,
        token_holders: 3,
        members: [
          {
            user_id: 'u1',
            email: 'dana@example.com',
            name: 'Dana Novak',
            token_minted_at: '2026-09-01T08:00:00Z',
            last_received_at: null,
            last_upload_at: '2026-10-22T09:00:00Z',
          },
        ],
      })
    return json({ detail: 'unhandled' }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount(quietTelemetry: boolean) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
    ...(quietTelemetry ? { quiet_telemetry: true } : {}),
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PAGE] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

it('shows the quiet section when the server answers', async () => {
  mount(true)
  expect(await screen.findByText('Telemetry gone quiet')).toBeTruthy()
  expect(await screen.findByText('Dana Novak')).toBeTruthy()
  expect(screen.getByText('dana@example.com')).toBeTruthy()
  expect(screen.getByText('None retained')).toBeTruthy()
  expect(screen.getByRole('link', { name: /Dana Novak/ }).getAttribute('href')).toBe(
    '/admin/users/u1',
  )
})

it('hides the section and skips the request when the switch is off', async () => {
  mount(false)
  expect(await screen.findByText('This window')).toBeTruthy()
  await new Promise((resolve) => setTimeout(resolve, 200))
  expect(screen.queryByText('Telemetry gone quiet')).toBeNull()
  expect(requested).not.toContain('/api/admin/telemetry/quiet')
})
