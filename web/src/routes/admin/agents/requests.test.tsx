import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

const PAGE = '/admin/agents/requests'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-10-08T12:00:00Z'))
  handlers.clear()
  calls.length = 0
  window.localStorage.clear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    calls.push({ method: req.method, path: url.pathname })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const REQUEST_FINANCE = {
  request_id: 'r1',
  group_id: 'g2',
  group: 'Finance',
  requested_by_email: 'dana@example.com',
  requested_by_owner: true,
  is_everyone: false,
  member_count: 12,
  created_at: '2026-10-07T12:00:00Z',
}
const REQUEST_EVERYONE = {
  ...REQUEST_FINANCE,
  request_id: 'r2',
  group_id: 'g-everyone',
  group: 'Everyone',
  is_everyone: true,
  member_count: 140,
  created_at: '2026-10-05T12:00:00Z',
}
const AGENT = {
  id: 'a3',
  name: 'Pipeline notes',
  slug: 'pipeline-notes',
  role: 'Keeps pipeline notes',
  status: 'draft',
  is_default: false,
  owner_id: 'u3',
  owner_email: 'dana@example.com',
  owner_name: 'Dana Novak',
  owner_state: 'active',
  reach: {
    kind: 'narrowed',
    knowledge: 1,
    plugins: 1,
    knowledge_names: ['Sales wiki'],
    plugin_names: ['Chart maker'],
    tables_mode: 'selected',
    plugins_mode: 'selected',
    connections_mode: 'selected',
    memory_mode: 'selected',
  },
  pending_shares: [REQUEST_FINANCE, REQUEST_EVERYONE],
  shares: [],
  shares_known: true,
  live_tokens: 0,
  tokens_known: true,
  updated_at: null,
}
const OTHER_AGENT = {
  ...AGENT,
  id: 'a4',
  name: 'Revenue helper',
  status: 'ready',
  owner_name: 'Ada',
  owner_email: 'ada@example.com',
  reach: {
    kind: 'all',
    knowledge: 0,
    plugins: 0,
    knowledge_names: [],
    plugin_names: [],
    tables_mode: 'all',
    plugins_mode: 'all',
    connections_mode: 'all',
    memory_mode: 'all',
  },
  pending_shares: [
    {
      ...REQUEST_FINANCE,
      request_id: 'r3',
      group: 'Sales',
      member_count: 1,
      created_at: '2026-10-03T09:00:00Z',
    },
  ],
}
const INVENTORY = {
  approvals_enabled: true,
  pending_total: 3,
  rows: [AGENT, OTHER_AGENT],
  total: 2,
  leaver_count: 0,
  leaver_tokens: 0,
  owners: 2,
}
const NOTHING = { ...INVENTORY, rows: [], total: 0, owners: 0, pending_total: 0 }

const TABS = [
  { label: 'All agents', href: '/admin/agents', active: false },
  { label: 'Requests', href: '/admin/agents/requests', active: true },
]

function mount(overrides: Record<string, Handler> = {}, entry: string = PAGE) {
  handlers.set('GET /api/admin/agents', () => json(INVENTORY))
  handlers.set('GET /api/admin/share-requests', () =>
    json({ data: [], total: 0, limit: 100, skip: 0 }),
  )
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Admin', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true, section_tabs: TABS }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

const waitingRows = async () => {
  await screen.findByTestId('request-summary')
  return screen
    .getAllByRole('row', { hidden: true })
    .slice(1)
    .filter((r) => !r.classList.contains('fbar-grouprow'))
}

describe('Agents → Requests tab', () => {
  it('sits under Content → Agents and says that decided items leave it', async () => {
    mount()
    await waitingRows()
    expect(screen.getByRole('heading', { level: 1, name: 'Agents' })).toBeInTheDocument()
    expect(screen.getByText('Content')).toBeInTheDocument()
    expect(
      screen.getByText(
        'Requests to share an agent or an agent template with a group. Each one leaves this list once an admin decides.',
      ),
    ).toBeInTheDocument()
  })

  it('shows the All agents and Requests tabs, Requests selected and counting what waits', async () => {
    mount()
    await waitingRows()
    const tabs = screen.getAllByRole('tab')
    expect(tabs.map((t) => t.textContent)).toEqual(['All agents', 'Requests 3'])
    expect(tabs[0]).toHaveAttribute('href', '/admin/agents')
    expect(tabs[0]).toHaveAttribute('aria-selected', 'false')
    expect(tabs[1]).toHaveAttribute('href', '/admin/agents/requests')
    expect(tabs[1]).toHaveAttribute('aria-selected', 'true')
  })

  it('lists one row per request, oldest first', async () => {
    mount()
    const rows = (await waitingRows()) as [HTMLElement, HTMLElement, HTMLElement]
    expect(rows).toHaveLength(3)
    // Sales (3 Oct) has waited longest, then Everyone (5 Oct), then Finance (7 Oct).
    const [sales, everyone, finance] = rows
    expect(within(sales).getByText('Sales')).toBeInTheDocument()
    expect(within(sales).getByText('5 days ago')).toBeInTheDocument()
    expect(within(sales).getByText('Revenue helper')).toBeInTheDocument()
    expect(within(everyone).getByText('140 people')).toBeInTheDocument()
    expect(within(everyone).getByText('Pipeline notes')).toBeInTheDocument()
    expect(within(finance).getByText('12 people besides Dana')).toBeInTheDocument()
    expect(within(finance).getByText('Dana Novak')).toBeInTheDocument()
    expect(screen.getByTestId('request-summary')).toHaveTextContent(
      '3 waiting · oldest 5 days ago · 1 for everyone',
    )
  })

  it('says nothing is waiting when no queue has anything', async () => {
    mount({ 'GET /api/admin/agents': () => json(NOTHING) })
    expect(await screen.findByText('Nothing is waiting for you.')).toBeInTheDocument()
    expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual(['All agents', 'Requests'])
  })

  it('shows a loading state', async () => {
    mount({ 'GET /api/admin/agents': () => new Promise<Response>(() => {}) })
    expect(await screen.findByText('Loading requests…')).toBeInTheDocument()
  })

  it('reports a failed load instead of the empty state', async () => {
    mount({ 'GET /api/admin/agents': () => json({ detail: 'database is down' }, 500) })
    expect(
      await screen.findByText(/Couldn't load the share requests\. Database is down/),
    ).toBeInTheDocument()
    expect(screen.queryByText('Nothing is waiting for you.')).toBeNull()
  })

  it('warns when the share queue could not be read', async () => {
    mount({ 'GET /api/admin/agents': () => json({ ...INVENTORY, pending_total: null, rows: [] }) })
    expect(await screen.findByText(/Agent share requests couldn’t be loaded/)).toBeInTheDocument()
    expect(screen.queryByText('Nothing is waiting for you.')).toBeNull()
  })

  it('opens the review for the request named by #request-<id>', async () => {
    mount(
      {
        'GET /api/admin/agents/a3/sharing-history': () =>
          json({ agent_id: 'a3', approvals_enabled: true, events: [] }),
      },
      '/admin/agents/requests#request-r2',
    )
    expect(await screen.findByText(/wants to share it with/)).toHaveTextContent(
      'Dana Novak wants to share it with Everyone',
    )
    expect(screen.getAllByText('Pipeline notes').length).toBeGreaterThan(0)
  })

  it('approves a named group from the review and tells the admin', async () => {
    let body: unknown
    let refetched = 0
    mount({
      'GET /api/admin/agents': () => {
        refetched += 1
        return json(INVENTORY)
      },
      'GET /api/admin/agents/a3/sharing-history': () => json({ events: [] }),
      'GET /api/admin/agents/a3/share-preview': () =>
        json({
          agent_id: 'a3',
          group_id: 'g1',
          group_name: 'Finance',
          is_everyone: false,
          items: [],
          everything_areas: [],
          truncated: {},
          area_counts: {},
          unresolved_areas: [],
          other_access: [],
          owner_only_connections: [],
          flags: [],
          severity: 'review',
          severity_reasons: [],
          why: null,
          summary: {
            who: { people: 12, group_name: 'Finance', is_everyone: false },
            whose_login: {
              owner_connections: [],
              each_person: false,
              shared_connections: [],
              known: true,
            },
            can_change: [],
            new_access: {
              new_count: 0,
              has_count: 0,
              total_count: 0,
              memory_count: 0,
              unchecked_count: 0,
              open_ended: false,
              open_areas: [],
            },
          },
        }),
      'PATCH /api/admin/share-requests/r1': async (req) => {
        body = await req.json()
        return json({ id: 'r1' })
      },
    })
    const [, , finance] = (await waitingRows()) as HTMLElement[]
    await userEvent.click(within(finance!).getByText('12 people besides Dana'))
    await userEvent.click(await screen.findByRole('button', { name: 'Approve…' }))
    const confirm = await screen.findByRole('dialog', {
      name: 'Approve “Pipeline notes” for Finance?',
    })
    await userEvent.click(within(confirm).getByRole('button', { name: 'Approve' }))
    // The agent has another waiting request: the drawer moves on and says so in a strip.
    expect(await screen.findByTestId('review-notice')).toHaveTextContent(
      'Finance approved · Next for this agent: Everyone (1 left)',
    )
    expect(body).toEqual({ decision: 'approve' })
    await waitFor(() => expect(refetched).toBeGreaterThan(1))
  })

  it('declines with a reason from the review', async () => {
    let body: unknown
    mount({
      'GET /api/admin/agents/a3/sharing-history': () => json({ events: [] }),
      'PATCH /api/admin/share-requests/r1': async (req) => {
        body = await req.json()
        return json({ id: 'r1' })
      },
    })
    const [, , finance] = (await waitingRows()) as HTMLElement[]
    await userEvent.click(within(finance!).getByText('12 people besides Dana'))
    await userEvent.click(await screen.findByRole('button', { name: 'Decline…' }))
    const dialogs = await screen.findAllByRole('dialog')
    const dialog = dialogs.at(-1)!
    await userEvent.type(within(dialog).getByRole('textbox'), 'Not ready yet')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Decline' }))
    expect(await screen.findByTestId('review-notice')).toHaveTextContent(
      'Finance declined · Next for this agent: Everyone (1 left)',
    )
    expect(body).toEqual({ decision: 'reject', note: 'Not ready yet' })
  })

  it('lists template share requests as rows of the same table and approves one', async () => {
    let body: unknown
    let query = ''
    const TEMPLATE_REQUEST = {
      id: 'tr1',
      resource_type: 'store_entity',
      resource_id: 'e9',
      resource_name: 'Month-end close check',
      resource_kind: 'template',
      resource_description: 'Checks the close for gaps before the books are final.',
      requested_group_id: 'g7',
      requested_group_name: 'Sales Ops',
      is_everyone: false,
      member_count: 4,
      requested_by: 'u3',
      requested_by_email: 'dana@example.com',
      requested_by_name: 'Dana Novak',
      status: 'pending',
      created_at: '2026-10-06T12:00:00Z',
    }
    mount({
      'GET /api/admin/share-requests': (req) => {
        query = new URL(req.url).search
        return json({ data: [TEMPLATE_REQUEST], total: 1, limit: 100, skip: 0 })
      },
      'PATCH /api/admin/share-requests/tr1': async (req) => {
        body = await req.json()
        return json({ ...TEMPLATE_REQUEST, status: 'approved' })
      },
    })
    await waitingRows()
    const row = await waitFor(() => {
      const found = screen
        .getAllByRole('row', { hidden: true })
        .find((r) => within(r).queryByText('Month-end close check'))
      expect(found).toBeDefined()
      return found as HTMLElement
    })
    expect(within(row).getByText('Template')).toBeInTheDocument()
    expect(within(row).getByText('Sales Ops')).toBeInTheDocument()
    expect(within(row).getByText('4 people besides Dana')).toBeInTheDocument()
    expect(screen.getByTestId('request-summary')).toHaveTextContent(/^4 waiting/)
    expect(query).toContain('resource_type=store_entity')
    expect(screen.getAllByRole('tab')[1]).toHaveTextContent('Requests 4')
    await userEvent.click(within(row).getByRole('button', { name: /Month-end close check/ }))
    const panel = await screen.findByRole('dialog')
    expect(within(panel).getByRole('link', { name: 'Open the template' })).toHaveAttribute(
      'href',
      '/agents?view=templates&tpl=e9',
    )
    await userEvent.click(within(panel).getByRole('button', { name: 'Approve' }))
    await waitFor(() => expect(body).toEqual({ decision: 'approve' }))
  })
})
