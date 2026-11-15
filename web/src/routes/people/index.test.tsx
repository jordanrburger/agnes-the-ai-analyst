import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const UNITS = {
  units: [
    {
      name: 'Data Platform',
      unit_path: ['Data Platform'],
      member_count: 3,
      agent_count: 0,
      children: [],
    },
    { name: 'Sales', unit_path: ['Sales'], member_count: 2, agent_count: 0, children: [] },
  ],
}

const SEARCH = {
  data: [],
  has_more: false,
  next_cursor: null,
  total: 0,
  directory_empty: false,
  view_unavailable: null,
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  localStorage.clear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
    const raw = input instanceof Request ? input.url : String(input)
    const url = new URL(raw, 'http://localhost')
    if (url.pathname === '/api/directory/units') return json(UNITS)
    if (url.pathname === '/api/directory/people') return json(SEARCH)
    return json({ detail: `unhandled ${url.pathname}` }, 500)
  })
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function mount(url: string) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/people',
    routes: [{ path: '/people', spa: true }],
    flags: { guards: { people: true, directory: true }, not_found: [], access: {} },
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [url] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('the People route', () => {
  it('titles every view People and names the list tab Everyone', async () => {
    mount('/people?view=units')
    expect(await screen.findByRole('heading', { level: 1, name: 'People' })).toBeInTheDocument()
    expect(screen.getByText('Everyone')).toBeInTheDocument()
    expect(screen.getByText('Reporting lines')).toBeInTheDocument()
  })

  it('keeps the space typed in the Units filter while the person pauses', async () => {
    mount('/people?view=units')
    const filter = await screen.findByRole('searchbox', { name: 'Find a unit' })
    await userEvent.type(filter, 'data ')
    await new Promise((resolve) => setTimeout(resolve, 600))
    expect(filter).toHaveValue('data ')
    await userEvent.type(filter, 'platform')
    expect(filter).toHaveValue('data platform')
    expect(screen.getAllByText('Data Platform').length).toBeGreaterThan(0)
    expect(screen.queryByText(/No unit matches/)).toBeNull()
  })
})
