import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import type { AdminRecipe } from './api'

const PATH = '/admin/recipes/rcp1'

const RECIPE: AdminRecipe = {
  id: 'rcp1',
  slug: 'weekly-revenue',
  title: 'Weekly Revenue',
  description: 'Revenue grouped by ISO week.',
  sql_template: 'SELECT 1',
  status: 'prod',
  related_table_ids: [],
}

type Call = { method: string; path: string; body: unknown }
let calls: Call[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  calls = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = input instanceof Request ? input : new Request(input.toString(), init)
    const url = new URL(request.url, 'http://localhost')
    const text = await request.text()
    calls.push({ method: request.method, path: url.pathname, body: text ? JSON.parse(text) : null })
    if (url.pathname !== '/api/admin/recipes/rcp1') return json({ detail: 'unhandled' }, 500)
    if (request.method === 'GET') return json(RECIPE)
    if (request.method === 'PUT') return json({ ...RECIPE, ...(JSON.parse(text) as object) })
    if (request.method === 'DELETE') return new Response(null, { status: 204 })
    return json({ detail: 'unhandled' }, 500)
  })
  vi.stubGlobal('location', { ...window.location, assign: vi.fn() })
})
afterEach(() => vi.unstubAllGlobals())

function mount() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true, can_chat: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Agnes', brand: 'Agnes' },
    route: PATH,
    routes: [{ path: '/admin/recipes/{recipe_id}', spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PATH] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('AdminRecipeEdit', () => {
  it('saves an edited title through the admin recipe endpoint', async () => {
    mount()
    const title = await screen.findByLabelText(/^Title/)
    fireEvent.change(title, { target: { value: 'Weekly Net Revenue' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save recipe' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(calls.find((c) => c.method === 'PUT')?.body).toMatchObject({
      title: 'Weekly Net Revenue',
      status: 'prod',
      sql_template: 'SELECT 1',
    })
  })

  it('deletes the recipe only after the confirmation', async () => {
    mount()
    await screen.findByText('Danger zone')
    fireEvent.click(screen.getByRole('button', { name: 'Delete recipe…' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    const dialog = screen.getByRole('dialog', { name: 'Delete Weekly Revenue?' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete recipe' }))
    await waitFor(() =>
      expect(window.location.assign).toHaveBeenCalledWith('/library?section=recipe'),
    )
    expect(calls.filter((c) => c.method === 'DELETE')).toHaveLength(1)
  })
})
