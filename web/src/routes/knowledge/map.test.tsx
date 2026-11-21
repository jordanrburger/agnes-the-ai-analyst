import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const METRIC = { id: 'm1', type: 'metric', attrs: { name: { value: 'Net Promoter Score' } } }
const TABLE = { id: 't1', type: 'table', attrs: { name: { value: 'Nps responses' } } }
const EDGE = { id: 'e1', src: 'm1', dst: 't1', type: 'computed_from' }

beforeEach(() => {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(new Request(input, init).url)
    if (url.pathname === '/api/graph/type-map')
      return json({
        types: [
          { type: 'metric', count: 1 },
          { type: 'table', count: 1 },
        ],
        total: 2,
        edge_types: [{ type: 'computed_from', count: 1 }],
      })
    if (url.pathname === '/api/graph/edges') return json({ nodes: [METRIC, TABLE], edges: [EDGE] })
    if (url.pathname === '/api/graph/neighbors')
      return json({ nodes: [METRIC, TABLE], edges: [EDGE] })
    if (url.pathname.endsWith('/claims')) return json({ claims: [] })
    if (url.pathname === '/api/collections') return json({ items: [] })
    return json({ detail: `unhandled ${url.pathname}` }, 500)
  })
  window.localStorage.clear()
})
afterEach(() => vi.unstubAllGlobals())

function mount(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'person@example.com', name: 'Pat', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/knowledge/map',
    routes: [{ path: '/knowledge/map', spa: true }],
    switches: { plugins_destination: true, agents_inbox_next: false, knowledge: true },
  }
  const history = createMemoryHistory({ initialEntries: [path] })
  const router = createAppRouter(bootstrap, api, history)
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

describe('Brain map', () => {
  it('shows the documents graph without topics', async () => {
    mount('/knowledge/map')
    expect(
      await screen.findByText('2 entities and 1 relationships found in the sources you can read.'),
    ).toBeInTheDocument()
    const map = document.querySelector<HTMLElement>('.kmap-page')!
    expect(within(map).queryByText(/topics?/i)).not.toBeInTheDocument()
    expect(within(map).queryByText(/data packages?/i)).not.toBeInTheDocument()
  })

  it('opens a picked dot in place and moves along its connections', async () => {
    const router = mount('/knowledge/map?pick=m1')
    const panel = await screen.findByRole('region', { name: 'Net Promoter Score' })
    const connections = await waitFor(() => {
      const group = panel.querySelector<HTMLElement>('.knowledge-group')
      expect(group).not.toBeNull()
      return group!
    })
    fireEvent.click(within(connections).getByRole('button', { name: /Nps responses/ }))
    await waitFor(() => expect(router.state.location.search).toMatchObject({ pick: 't1' }))
    expect(router.state.location.pathname).toBe('/knowledge/map')
  })
})
