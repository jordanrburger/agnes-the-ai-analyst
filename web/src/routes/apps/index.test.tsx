import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PILOT = '/apps'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const HOSTED_APP = {
  id: 'app_1',
  slug: 'my-app',
  name: 'My App',
  owner_user_id: 'user_1',
  owner_email: 'ada@example.com',
  repo_mode: 'internal',
  managed: true,
  data_identity: 'owner',
  data_package_ids: [],
  state: 'running',
  state_label: 'running',
  kind: 'hosted',
  url: 'https://my-app.example.com',
  effective_description: 'a hosted app',
  reachable: true,
}

const LINKED_APP = {
  id: 'app_2',
  slug: 'linked-app',
  name: 'Linked App',
  owner_user_id: 'system',
  owner_email: 'keboola',
  repo_mode: 'linked',
  managed: false,
  data_identity: 'owner',
  data_package_ids: [],
  state: 'linked',
  state_label: 'linked',
  kind: 'linked',
  url: 'https://external.example.com',
  effective_description: 'a linked app',
  reachable: true,
}

const STOPPED_APP = {
  ...HOSTED_APP,
  id: 'app_3',
  slug: 'stopped-app',
  name: 'Stopped App',
  state: 'stopped',
  url: 'https://stopped-app.example.com',
  reachable: false,
}

function rowOf(name: string) {
  const row = screen.getByRole('link', { name }).closest('tr')
  if (!row) throw new Error(`no row for ${name}`)
  return within(row)
}

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/data-apps', () => json([HOSTED_APP, LINKED_APP, STOPPED_APP]))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PILOT,
    routes: [{ path: PILOT, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PILOT] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('DataAppsIndexPage', () => {
  it('lists a hosted app with its owner, running state and Open link', async () => {
    mount()
    await screen.findByText('My App')
    expect(screen.getByRole('link', { name: 'My App' })).toHaveAttribute(
      'href',
      '/apps/detail/my-app',
    )
    expect(rowOf('My App').getByText('ada@example.com')).toBeInTheDocument()
    expect(rowOf('My App').getByText('running')).toBeInTheDocument()
    expect(rowOf('My App').getByRole('link', { name: /Open/ })).toHaveAttribute(
      'href',
      'https://my-app.example.com',
    )
  })

  it('shows a linked app as Keboola-owned, badge "linked", opening its external URL', async () => {
    mount()
    await screen.findByText('Linked App')
    const row = rowOf('Linked App')
    expect(row.getByText('Keboola')).toBeInTheDocument()
    expect(row.getByText('linked')).toBeInTheDocument()
    expect(row.getByRole('link', { name: /Open/ })).toHaveAttribute(
      'href',
      'https://external.example.com',
    )
  })

  it('shows a stopped hosted app as not running, with no Open link', async () => {
    mount()
    await screen.findByText('Stopped App')
    const row = rowOf('Stopped App')
    expect(row.getByText('not running')).toBeInTheDocument()
    expect(row.queryByRole('link', { name: /Open/ })).toBeNull()
  })

  it('shows the no-apps empty state when the feature is on with nothing to list', async () => {
    mount({ 'GET /api/data-apps': () => json([]) })
    await screen.findByText('No data apps yet.')
  })

  it('shows the feature-disabled empty state on a 404', async () => {
    mount({ 'GET /api/data-apps': () => json({ detail: 'data_apps_disabled' }, 404) })
    await screen.findByText("Data apps aren't enabled on this instance.")
  })
})
