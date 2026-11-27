import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PATH = '/admin/apps'

const APP = {
  slug: 'planner',
  name: 'Planner',
  kind: 'hosted',
  state: 'running',
  owner_email: 'owner@example.com',
  data_identity: 'owner',
  tables: 2,
  usage_tracking: true,
  idle_days: 12,
  last_request_at: '2026-10-01T10:00:00Z',
  opens_total: 5,
  opens_unique: 2,
}

function json(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(new Request(input, init).url)
    if (url.pathname === '/api/admin/data-apps/usage') return json({ apps: [APP] })
    return json({})
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount(entry = PATH) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PATH,
    routes: [{ path: PATH, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('Admin apps list', () => {
  it('lists every app through the shared list and wires the admin actions into it', async () => {
    mount()
    await screen.findByRole('button', { name: 'Actions for Planner' })
    expect(screen.getByRole('button', { name: 'Remove unused apps' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Actions for Planner' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Transfer ownership…' }))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
  })

  it('keeps the admin facts in the table', async () => {
    mount()
    await screen.findByRole('button', { name: 'Actions for Planner' })
    await userEvent.click(screen.getByRole('button', { name: /^Display/ }))
    await userEvent.click(await screen.findByRole('radio', { name: /list/i }))
    expect(await screen.findByRole('columnheader', { name: 'Last used' })).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'Data identity' })).toBeInTheDocument()
    expect(screen.getByText('unused for 12 days')).toBeInTheDocument()
  })
})
