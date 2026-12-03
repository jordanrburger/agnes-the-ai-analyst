import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PATH = '/admin/issues/connectors'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  window.localStorage.clear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const text = await req.clone().text()
    calls.push({ method: req.method, path: url.pathname, body: text ? JSON.parse(text) : null })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const CONNECTOR = {
  id: 'icn_1',
  name: 'Support chat',
  service_account_id: 'sa1',
  service_account_email: 'icn-1@service.local',
  service_account_active: true,
  enabled: true,
  opens_threads: true,
  match_email_domains: ['example.com'],
  filing_cap_per_min: 20,
  comment_cap_per_min: 120,
  answers_first: false,
  answer_timeout_minutes: 30,
  shares_people: false,
  filing_paused_at: '2026-12-01T10:00:00Z',
  filing_paused_reason: 'too many reports',
  cursor_epoch: 0,
  last_feed_read_at: null,
  last_feed_position: null,
  unacked_events: 3,
  created_at: '2026-11-01T10:00:00Z',
  created_by: 'admin@example.com',
  updated_at: '2026-11-01T10:00:00Z',
}

const TOKEN = { id: 't2', prefix: 'agp_', token: 'agp_secret_value', expires_at: null }

function mount() {
  handlers.set('GET /api/admin/issue-connectors', () =>
    json({ data: [CONNECTOR], has_more: false, next_cursor: null }),
  )
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PATH,
    routes: [{ path: PATH, spa: true, section_tabs: [] }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PATH] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

async function openRowMenu(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('button', { name: 'Actions for Support chat' }))
}

describe('Issue Connectors admin page', () => {
  it('offers Resume filing on a paused connector', async () => {
    const user = userEvent.setup()
    handlers.set('PATCH /api/admin/issue-connectors/icn_1', () => json(CONNECTOR))
    mount()
    await openRowMenu(user)
    await user.click(await screen.findByRole('menuitem', { name: 'Resume filing' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ resume_filing: true })
  })

  it('creates a connector and shows its token once', async () => {
    const user = userEvent.setup()
    handlers.set('POST /api/admin/issue-connectors', () =>
      json({ connector: { ...CONNECTOR, id: 'icn_2', name: 'Desk' }, token: TOKEN }, 201),
    )
    mount()
    await screen.findByText('Support chat')
    await user.click(screen.getAllByRole('button', { name: 'New Issue Connector' })[0]!)
    await user.type(screen.getByLabelText('Name'), 'Desk')
    await user.type(screen.getByLabelText('Email domains'), 'a.com{enter}b.com')
    await user.click(screen.getByRole('button', { name: 'Create' }))
    expect(await screen.findByRole('dialog', { name: 'Token for Desk' })).toBeTruthy()
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({
      name: 'Desk',
      match_email_domains: ['a.com', 'b.com'],
      opens_threads: false,
      shares_people: false,
      token_expires_in_days: null,
    })
  })

  it('rotates a token after confirming and shows the new one', async () => {
    const user = userEvent.setup()
    handlers.set('POST /api/admin/issue-connectors/icn_1/token', () =>
      json({ connector: CONNECTOR, token: TOKEN, revoked_tokens: 2 }),
    )
    mount()
    await openRowMenu(user)
    await user.click(await screen.findByRole('menuitem', { name: 'Rotate token…' }))
    await user.click(await screen.findByRole('button', { name: 'Rotate token' }))
    expect(await screen.findByRole('dialog', { name: 'Token for Support chat' })).toBeTruthy()
    expect(calls.find((c) => c.path.endsWith('/token'))?.body).toEqual({})
  })

  it('saves only the changed fields and asks before turning it off', async () => {
    const user = userEvent.setup()
    handlers.set('PATCH /api/admin/issue-connectors/icn_1', () =>
      json({ ...CONNECTOR, enabled: false }),
    )
    mount()
    await openRowMenu(user)
    await user.click(await screen.findByRole('menuitem', { name: 'Edit…' }))
    await user.click(await screen.findByRole('checkbox', { name: /Turned on/ }))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await user.click(await screen.findByRole('button', { name: 'Save anyway' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({
      enabled: false,
      resume_filing: false,
    })
  })
})
