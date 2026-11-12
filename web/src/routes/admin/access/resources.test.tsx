import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

const OVERVIEW = {
  groups: [
    {
      id: 'g-all',
      name: 'Everyone',
      display_name: 'Everyone',
      is_everyone: true,
      is_system: true,
      is_google_managed: false,
      member_count: 5,
      grant_count: 0,
    },
    {
      id: 'g-fin',
      name: 'Finance',
      display_name: 'Finance',
      is_everyone: false,
      is_system: false,
      is_google_managed: false,
      member_count: 3,
      grant_count: 1,
    },
  ],
  audiences: [],
  grants: [
    {
      id: 'gr-1',
      group_id: 'g-fin',
      resource_type: 'data_package',
      resource_id: 'sales',
      requirement: 'available',
      audience: 'g-fin',
      section: 'change_here',
      source: 'access_page',
    },
  ],
  resources: [
    {
      type_key: 'data_package',
      type_display: 'Data packages',
      type_description: 'An admin-curated set of data tables.',
      family: 'knowledge',
      family_display: 'Knowledge',
      blocks: [
        {
          id: 'b',
          name: 'All',
          items: [
            { resource_id: 'sales', name: 'Sales core' },
            { resource_id: 'ops', name: 'Operations' },
          ],
        },
      ],
    },
  ],
  families: [{ key: 'knowledge', display_name: 'Knowledge' }],
  mcp_tool_grants: {},
  account_total: 5,
}

let tierStatus = 200
const calls: { method: string; path: string; body: string }[] = []

beforeEach(() => {
  tierStatus = 200
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(input, init)
    const url = new URL(request.url)
    calls.push({ method: request.method, path: url.pathname, body: await request.clone().text() })
    if (url.pathname === '/api/admin/access-overview')
      return new Response(JSON.stringify(OVERVIEW), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    if (url.pathname === '/api/admin/grants/gr-1' && request.method === 'PUT')
      return new Response(
        JSON.stringify(tierStatus === 200 ? { id: 'gr-1' } : { detail: 'refused' }),
        {
          status: tierStatus,
          headers: { 'Content-Type': 'application/json' },
        },
      )
    return new Response('{}', { status: 500 })
  })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function mount(url = '/admin/access/resources') {
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: 'u-me', email: 'ada@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/admin/access/resources',
    routes: [{ path: '/admin/access/resources', spa: true }],
  }
  const history = createMemoryHistory({ initialEntries: [url] })
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RouterProvider router={createAppRouter(bootstrap, api, history)} />
    </QueryClientProvider>,
  )
  return { history }
}

describe('/admin/access/resources', () => {
  it('lists each resource with who holds it, and says when nobody does', async () => {
    mount()
    const sales = (await screen.findByText('Sales core')).closest('tr')!
    expect(within(sales).getByRole('link', { name: /Finance/ })).toBeInTheDocument()
    const ops = screen.getByText('Operations').closest('tr')!
    expect(within(ops).getByText('Granted to nobody')).toBeInTheDocument()
  })

  it('keeps a digits-only search typed into the address', async () => {
    mount('/admin/access/resources?q=2025')
    expect(
      await screen.findByRole('searchbox', { name: 'Search everything that can be granted' }),
    ).toHaveValue('2025')
  })

  it('opens a resource beside the list and saves a tier change at once', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await user.click(await screen.findByText('Sales core'))
    await waitFor(() => expect(history.location.search).toContain('resource='))
    await user.click(await screen.findByRole('combobox', { name: 'Tier for Finance' }))
    await user.click(await screen.findByRole('option', { name: 'Automatic' }))
    await waitFor(() =>
      expect(calls).toContainEqual(
        expect.objectContaining({
          method: 'PUT',
          path: '/api/admin/grants/gr-1',
          body: '{"requirement":"required"}',
        }),
      ),
    )
  })

  it('puts the tier back when the save is refused', async () => {
    tierStatus = 409
    const user = userEvent.setup()
    mount('/admin/access/resources?resource=data_package:sales')
    const select = await screen.findByRole('combobox', { name: 'Tier for Finance' })
    await user.click(select)
    await user.click(await screen.findByRole('option', { name: 'Automatic' }))
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: 'Tier for Finance' })).toHaveTextContent(
        'Optional',
      ),
    )
  })
})
