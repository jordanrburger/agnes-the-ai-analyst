import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import { ACCESS_QUERY_KEY, READ_ONLY_REASON } from './access'

const PATH = '/admin/server-config/server'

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
    const handler = handlers.get(`${req.method} ${new URL(req.url).pathname}`)
    return handler ? handler(req) : json({ detail: 'unhandled' }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

const setting = (key: string, label: string, over: Record<string, unknown> = {}) => ({
  key,
  section: 'server',
  path: [key.split('.')[1]],
  label,
  area: 'server',
  group: 'Basics',
  essential: 1,
  tier: 'basic',
  kind: 'text',
  value: 'x',
  default: null,
  source: 'changed',
  locked: false,
  lock_reason: null,
  effect: 'live',
  needs_confirmation: false,
  overridden: true,
  reset_value: null,
  reset_source: 'default',
  ...over,
})

const SETTINGS = {
  areas: [{ id: 'server', name: 'Server', about: 'The server.', operator: false }],
  cards: [],
  settings: [
    setting('server.alpha', 'Alpha', { essential: 1 }),
    setting('server.beta', 'Beta', { essential: 2 }),
    setting('server.gamma', 'Gamma', {
      essential: 3,
      locked: true,
      lock_reason: 'Set on the server (GAMMA).',
    }),
    setting('server.delta', 'Delta', {
      essential: 4,
      source: 'default',
      overridden: false,
      value: null,
    }),
  ],
}

async function mount(access: { mode: string; superAdmin: boolean }) {
  handlers.set('GET /api/admin/server-config/settings', () => json(SETTINGS))
  handlers.set('GET /api/me', () => json({ is_super_admin: access.superAdmin }))
  handlers.set('GET /api/health', () => json({ super_admin: access.mode }))
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme', brand: 'Agnes' },
    route: PATH,
    routes: [{ path: PATH, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PATH] }))
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  await screen.findByLabelText('Alpha')
  await waitFor(() => expect(queryClient.getQueryState(ACCESS_QUERY_KEY)?.status).toBe('success'))
}

async function exportCount() {
  await userEvent.click(await screen.findByRole('button', { name: 'Export' }))
  const said = await screen.findByText(/differ.* from the defaults/)
  return Number(said.textContent?.match(/^(\d+) setting/)?.[1])
}

describe('the server configuration area for an admin who is not a super admin', () => {
  it('disables the controls, exports what the page really holds and blames the server only where it locked', async () => {
    await mount({ mode: 'on', superAdmin: false })
    expect(await screen.findByText(READ_ONLY_REASON)).toBeInTheDocument()
    expect(screen.getByLabelText('Alpha')).toBeDisabled()
    expect(screen.getByLabelText('Beta')).toBeDisabled()
    expect(screen.getAllByText('Set by the server')).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Import' })).toHaveAttribute('aria-disabled', 'true')
    expect(await exportCount()).toBe(2)
  })

  it('leaves the same area editable for a super admin', async () => {
    await mount({ mode: 'on', superAdmin: true })
    expect(screen.getByLabelText('Alpha')).toBeEnabled()
    expect(screen.queryByText(READ_ONLY_REASON)).toBeNull()
    expect(screen.getAllByText('Set by the server')).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Import' })).toBeEnabled()
    expect(await exportCount()).toBe(2)
  })

  it('leaves it editable while super admin mode is off', async () => {
    await mount({ mode: 'off', superAdmin: false })
    expect(screen.getByLabelText('Alpha')).toBeEnabled()
    expect(screen.queryByText(READ_ONLY_REASON)).toBeNull()
  })
})
