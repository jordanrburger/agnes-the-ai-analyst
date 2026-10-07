import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PAGE = '/admin/requests'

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
  handlers.clear()
  calls.length = 0
  window.localStorage.clear()
  // The page reports through app.js's floating toast; render its message into
  // the document so assertions read it the way a person would.
  vi.stubGlobal('appToast', (opts: { msg: string; kind?: string }) => {
    const el = document.createElement('div')
    el.setAttribute('data-app-toast', opts.kind ?? 'info')
    el.textContent = opts.msg
    document.body.appendChild(el)
  })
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
  vi.unstubAllGlobals()
  document.querySelectorAll('[data-app-toast]').forEach((el) => el.remove())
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
  reach: { kind: 'all', knowledge: 0, plugins: 0, knowledge_names: [], plugin_names: [] },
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
const SUMMARY = {
  total: 5,
  types: [
    {
      key: 'store_submissions',
      label: 'Submissions to review',
      count: 2,
      oldest_at: '2026-10-03T08:00:00Z',
      href: '/admin/store/submissions?status=blocked_inline',
    },
    {
      key: 'agent_share_requests',
      label: 'Agent shares to approve',
      count: 3,
      oldest_at: '2026-10-03T09:00:00Z',
      href: '/admin/requests',
    },
    {
      key: 'memory_items',
      label: 'Corporate memory to approve',
      count: 1,
      oldest_at: null,
      href: '/admin/corporate-memory',
    },
  ],
}
const NOTHING = { ...INVENTORY, rows: [], total: 0, owners: 0, pending_total: 0 }

function mount(overrides: Record<string, Handler> = {}, entry: string = PAGE) {
  handlers.set('GET /api/admin/agents', () => json(INVENTORY))
  handlers.set('GET /api/admin/requests/summary', () => json(SUMMARY))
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
    routes: [{ path: PAGE, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

const cards = () => screen.getAllByTestId('request-card')

describe('AdminRequestsPage', () => {
  it('names the page and says that decided items leave it', async () => {
    mount()
    await screen.findByText('Agent shares (3)')
    expect(screen.getByRole('heading', { level: 1, name: 'Requests' })).toBeInTheDocument()
    expect(screen.getByText('Admin')).toBeInTheDocument()
    expect(
      screen.getByText(
        'Everything waiting for an admin decision. Items leave this list once someone decides.',
      ),
    ).toBeInTheDocument()
  })

  it('groups requests by agent, oldest first, with group size, reach, draft state and asker', async () => {
    mount()
    await screen.findByText('Agent shares (3)')
    const groups = screen.getAllByTestId('request-group') as [HTMLElement, HTMLElement]
    expect(groups).toHaveLength(2)
    // Revenue helper's request (3 Oct) is older than any of Pipeline notes' (5 and 7 Oct).
    const [revenue, pipeline] = groups
    expect(within(revenue).getByText('Revenue helper')).toBeInTheDocument()
    expect(within(revenue).getByText('Ready')).toBeInTheDocument()
    expect(within(revenue).getByText('Everything Ada can reach')).toBeInTheDocument()
    expect(within(revenue).getByText('Wants to share with Sales')).toBeInTheDocument()
    expect(
      within(revenue).getByText('Would reach 1 person · Asked by Ada · 3 Oct'),
    ).toBeInTheDocument()

    expect(within(pipeline).getByText('Pipeline notes')).toBeInTheDocument()
    expect(within(pipeline).getByText('Draft')).toBeInTheDocument()
    expect(within(pipeline).getByText('Dana Novak')).toBeInTheDocument()
    expect(
      within(pipeline).getByText('Knowledge: Sales wiki · Tools: Chart maker'),
    ).toBeInTheDocument()
    const [everyone, finance] = within(pipeline).getAllByTestId('request-card') as [
      HTMLElement,
      HTMLElement,
    ]
    expect(within(everyone).getByText('Wants to share with everyone')).toBeInTheDocument()
    expect(
      within(everyone).getByText(/Would reach Everyone on the instance \(140 people\)/),
    ).toBeInTheDocument()
    expect(within(finance).getByText('Wants to share with Finance')).toBeInTheDocument()
    expect(
      within(finance).getByText('Would reach 12 people · Asked by Dana Novak · 7 Oct'),
    ).toBeInTheDocument()
  })

  it('omits the head count when it could not be counted and says when nothing is attached', async () => {
    mount({
      'GET /api/admin/agents': () =>
        json({
          ...INVENTORY,
          rows: [
            {
              ...AGENT,
              reach: {
                kind: 'narrowed',
                knowledge: 0,
                plugins: 0,
                knowledge_names: [],
                plugin_names: [],
              },
              pending_shares: [{ ...REQUEST_FINANCE, member_count: null }],
            },
          ],
        }),
    })
    await screen.findByText('Agent shares (1)')
    const group = within(screen.getAllByTestId('request-group')[0] as HTMLElement)
    expect(group.queryByText(/Would reach/)).toBeNull()
    expect(group.getByText('Nothing attached yet')).toBeInTheDocument()
  })

  it('lists the other request types with count, oldest date and a Review link', async () => {
    mount()
    await screen.findByText('Other requests')
    const submissions = screen.getByText('Submissions to review').closest('li') as HTMLElement
    expect(within(submissions).getByText('2 · oldest 3 Oct')).toBeInTheDocument()
    expect(within(submissions).getByRole('link', { name: /Review/ })).toHaveAttribute(
      'href',
      '/admin/store/submissions?status=blocked_inline',
    )
    const memory = screen.getByText('Corporate memory to approve').closest('li') as HTMLElement
    expect(within(memory).getByText('1')).toBeInTheDocument()
    // Agent shares are shown as cards above, not as a second row.
    expect(screen.queryByText('Agent shares to approve')).toBeNull()
  })

  it('shows only the share queue when nothing else waits', async () => {
    mount({
      'GET /api/admin/requests/summary': () => json({ total: 3, types: [SUMMARY.types[1]] }),
    })
    await screen.findByText('Agent shares (3)')
    expect(screen.queryByText('Other requests')).toBeNull()
  })

  it('shows only other requests when no share waits', async () => {
    mount({ 'GET /api/admin/agents': () => json(NOTHING) })
    await screen.findByText('Other requests')
    expect(screen.queryByText(/Agent shares/)).toBeNull()
  })

  it('says nothing is waiting when no queue has anything', async () => {
    mount({
      'GET /api/admin/agents': () => json(NOTHING),
      'GET /api/admin/requests/summary': () => json({ total: 0, types: [] }),
    })
    expect(await screen.findByText('Nothing is waiting for you.')).toBeInTheDocument()
  })

  it('shows a loading state, then a failure that is not mistaken for empty', async () => {
    mount({ 'GET /api/admin/agents': () => new Promise<Response>(() => {}) })
    expect(await screen.findByText('Loading requests…')).toBeInTheDocument()
  })

  it('reports a failed load instead of the empty state', async () => {
    mount({ 'GET /api/admin/agents': () => json({ detail: 'database is down' }, 500) })
    expect(await screen.findByText(/Failed to load: database is down/)).toBeInTheDocument()
    expect(screen.queryByText('Nothing is waiting for you.')).toBeNull()
  })

  it('warns when the share queue could not be read', async () => {
    mount({ 'GET /api/admin/agents': () => json({ ...INVENTORY, pending_total: null, rows: [] }) })
    expect(await screen.findByText(/Agent share requests couldn’t be loaded/)).toBeInTheDocument()
    expect(screen.queryByText('Nothing is waiting for you.')).toBeNull()
  })

  it('highlights and scrolls to the card named by #request-<id>', async () => {
    const scroll = vi.fn()
    Element.prototype.scrollIntoView = scroll
    mount({}, '/admin/requests#request-r2')
    await screen.findByText('Agent shares (3)')
    await waitFor(() => expect(scroll).toHaveBeenCalled())
    const marked = cards().filter((c) => c.dataset.highlighted === 'true')
    expect(marked).toHaveLength(1)
    expect(
      within(marked[0] as HTMLElement).getByText('Wants to share with everyone'),
    ).toBeInTheDocument()
  })

  it('narrows to agent shares on ?type=agent_share', async () => {
    mount({}, '/admin/requests?type=agent_share')
    await screen.findByText('Agent shares (3)')
    expect(screen.queryByText('Other requests')).toBeNull()
    expect(screen.getByRole('link', { name: 'Show all requests' })).toHaveAttribute(
      'href',
      '/admin/requests',
    )
  })

  it('opens the agent’s side panel from the agent name', async () => {
    mount({
      'GET /api/admin/agents/a3/sharing-history': () =>
        json({ agent_id: 'a3', approvals_enabled: true, events: [] }),
    })
    await screen.findByText('Agent shares (3)')
    await userEvent.click(screen.getAllByRole('button', { name: 'Open “Pipeline notes”' })[0]!)
    const panel = await screen.findByRole('dialog', { name: 'Pipeline notes' })
    expect(within(panel).getByText('Owned by Dana Novak · Draft')).toBeInTheDocument()
  })

  describe('decisions', () => {
    it('approves a named group without a confirmation and tells the admin', async () => {
      let body: unknown
      let refetched = 0
      mount({
        'GET /api/admin/agents': () => {
          refetched += 1
          return json(INVENTORY)
        },
        'PATCH /api/admin/share-requests/r1': async (req) => {
          body = await req.json()
          return json({ id: 'r1' })
        },
      })
      await screen.findByText('Agent shares (3)')
      await userEvent.click(
        screen.getByRole('button', { name: 'Approve sharing “Pipeline notes” with Finance' }),
      )
      expect(
        await screen.findByText('Finance can now use “Pipeline notes”. Dana gets a notification.'),
      ).toBeInTheDocument()
      expect(body).toEqual({ decision: 'approve' })
      await waitFor(() => expect(refetched).toBeGreaterThan(1))
    })

    it('asks before letting everyone use an agent', async () => {
      let body: unknown
      mount({
        'PATCH /api/admin/share-requests/r2': async (req) => {
          body = await req.json()
          return json({ id: 'r2' })
        },
      })
      await screen.findByText('Agent shares (3)')
      await userEvent.click(
        screen.getByRole('button', { name: 'Approve sharing “Pipeline notes” with everyone' }),
      )
      const dialog = await screen.findByRole('dialog', {
        name: 'Let everyone use “Pipeline notes”?',
      })
      expect(body).toBeUndefined()
      await userEvent.click(within(dialog).getByRole('button', { name: 'Let everyone use it' }))
      await screen.findByText('Everyone can now use “Pipeline notes”. Dana gets a notification.')
      expect(body).toEqual({ decision: 'approve' })
    })

    it('declines with an optional reason', async () => {
      let body: unknown
      mount({
        'PATCH /api/admin/share-requests/r1': async (req) => {
          body = await req.json()
          return json({ id: 'r1' })
        },
      })
      await screen.findByText('Agent shares (3)')
      await userEvent.click(
        screen.getByRole('button', { name: 'Decline sharing “Pipeline notes” with Finance' }),
      )
      const dialog = await screen.findByRole('dialog', {
        name: 'Decline sharing “Pipeline notes” with Finance?',
      })
      await userEvent.type(within(dialog).getByRole('textbox'), 'Not ready yet')
      await userEvent.click(within(dialog).getByRole('button', { name: 'Decline' }))
      await screen.findByText('Declined. Dana gets a notification with your reason.')
      expect(body).toEqual({ decision: 'reject', note: 'Not ready yet' })
    })

    it('treats a 404 as already decided and refreshes', async () => {
      let refetched = 0
      mount({
        'GET /api/admin/agents': () => {
          refetched += 1
          return json(INVENTORY)
        },
        'PATCH /api/admin/share-requests/r1': () => json({ detail: 'gone' }, 404),
      })
      await screen.findByText('Agent shares (3)')
      await userEvent.click(
        screen.getByRole('button', { name: 'Approve sharing “Pipeline notes” with Finance' }),
      )
      await screen.findByText('That request was already decided or withdrawn.')
      await waitFor(() => expect(refetched).toBeGreaterThan(1))
    })

    it('reports other failures and lets the admin try again', async () => {
      mount({
        'PATCH /api/admin/share-requests/r1': () => json({ detail: 'database is down' }, 500),
      })
      await screen.findByText('Agent shares (3)')
      const approve = screen.getByRole('button', {
        name: 'Approve sharing “Pipeline notes” with Finance',
      })
      await userEvent.click(approve)
      await screen.findByText(/Could not save the decision: database is down/)
      await waitFor(() => expect(approve).toBeEnabled())
    })

    it('drops a decided request from the queue', async () => {
      let decided = false
      mount({
        'GET /api/admin/agents': () =>
          json(
            decided
              ? {
                  ...INVENTORY,
                  rows: [
                    { ...AGENT, pending_shares: [REQUEST_EVERYONE] },
                    { ...OTHER_AGENT, pending_shares: [] },
                  ],
                }
              : INVENTORY,
          ),
        'PATCH /api/admin/share-requests/r1': () => {
          decided = true
          return json({ id: 'r1' })
        },
      })
      await screen.findByText('Agent shares (3)')
      await userEvent.click(
        screen.getByRole('button', { name: 'Approve sharing “Pipeline notes” with Finance' }),
      )
      await screen.findByText('Agent shares (1)')
    })
  })
})
