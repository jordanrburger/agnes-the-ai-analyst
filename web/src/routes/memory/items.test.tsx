import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import {
  DISMISS_LABEL,
  RECEIVED_VIEWS,
  RESTORE_LABEL,
} from '../../features/received-memory/columns'

const PAGE = '/memory/items'
const calls: { method: string; path: string }[] = []
let dismissed = false

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const TITLE = 'Returns window'
const DISMISSED_VIEW = RECEIVED_VIEWS.find((view) => view.id === 'dismissed')!.label

function item() {
  return {
    id: 'mem_1',
    revision: 1,
    title: TITLE,
    statement: 'The returns window is thirty days.',
    domain_ids: ['md_company'],
    domain_names: ['Company'],
    scope: 'all',
    audience: 'all',
    evidence_count: 3,
    dismissed,
    updated_at: '2026-10-01T00:00:00Z',
  }
}

beforeEach(() => {
  calls.length = 0
  dismissed = false
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    calls.push({ method: req.method, path: url.pathname })
    if (req.method === 'GET' && url.pathname === '/api/memory/received')
      return json({ items: [item()] })
    if (req.method === 'PUT' && url.pathname === '/api/memory/received/mem_1/dismissal') {
      dismissed = true
      return json(item())
    }
    return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'person@example.com', name: 'Pat', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PAGE] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('Items you receive', () => {
  it('dismissing an item sends it to the Dismissed view', async () => {
    mount()
    const row = (await screen.findByText(TITLE)).closest('tr') as HTMLElement
    await userEvent.click(within(row).getByRole('button', { name: DISMISS_LABEL }))
    await waitFor(() =>
      expect(calls).toContainEqual({ method: 'PUT', path: '/api/memory/received/mem_1/dismissal' }),
    )
    await waitFor(() => expect(screen.queryByText(TITLE)).not.toBeInTheDocument())
    await userEvent.click(screen.getByRole('link', { name: new RegExp(DISMISSED_VIEW) }))
    const moved = (await screen.findByText(TITLE)).closest('tr') as HTMLElement
    expect(within(moved).getByRole('button', { name: RESTORE_LABEL })).toBeInTheDocument()
  })
})
