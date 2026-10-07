import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PAGE = '/admin/agents'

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

const ACTIVE_AGENT = {
  id: 'a1',
  name: 'Revenue helper',
  slug: 'revenue-helper',
  role: 'Answers revenue questions',
  status: 'ready',
  is_default: false,
  owner_id: 'u1',
  owner_email: 'ada@example.com',
  owner_name: 'Ada',
  owner_state: 'active',
  reach: { kind: 'narrowed', knowledge: 2, plugins: 1, knowledge_names: [], plugin_names: [] },
  pending_shares: [],
  shares: [{ group_id: 'g1', group: 'Finance', requirement: 'available' }],
  shares_known: true,
  live_tokens: 0,
  tokens_known: true,
  updated_at: null,
}
const LEAVER_AGENT = {
  ...ACTIVE_AGENT,
  id: 'a2',
  name: 'Churn digger',
  slug: 'churn-digger',
  owner_id: 'u2',
  owner_email: 'bob@example.com',
  owner_name: 'Bob',
  owner_state: 'deactivated',
  reach: { kind: 'all', knowledge: 0, plugins: 0, knowledge_names: [], plugin_names: [] },
  shares: [],
  live_tokens: 2,
}
const REQUEST_FINANCE = {
  request_id: 'r1',
  group_id: 'g2',
  group: 'Finance',
  requested_by_email: 'dana@example.com',
  requested_by_owner: true,
  is_everyone: false,
  created_at: '2026-10-06T12:00:00Z',
}
const REQUEST_EVERYONE = {
  ...REQUEST_FINANCE,
  request_id: 'r2',
  group_id: 'g-everyone',
  group: 'Everyone',
  is_everyone: true,
}
const PENDING_AGENT = {
  ...ACTIVE_AGENT,
  id: 'a3',
  name: 'Pipeline notes',
  slug: 'pipeline-notes',
  role: 'Keeps pipeline notes',
  status: 'draft',
  owner_id: 'u3',
  owner_email: 'dana@example.com',
  owner_name: 'Dana Novak',
  reach: {
    kind: 'narrowed',
    knowledge: 1,
    plugins: 1,
    knowledge_names: ['Sales wiki'],
    plugin_names: ['Chart maker'],
  },
  shares: [],
  pending_shares: [REQUEST_FINANCE, REQUEST_EVERYONE],
}
const INVENTORY = {
  approvals_enabled: true,
  pending_total: 0,
  rows: [ACTIVE_AGENT, LEAVER_AGENT],
  total: 2,
  leaver_count: 1,
  leaver_tokens: 2,
  owners: 2,
}

function rowOf(text: string) {
  return screen.getByText(text).closest('tr') as HTMLElement
}

function mount(overrides: Record<string, Handler> = {}, entry: string = PAGE) {
  handlers.set('GET /api/admin/agents', () => json(INVENTORY))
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
    routes: [
      {
        path: PAGE,
        spa: true,
        section_tabs: [
          { label: 'Data packages', href: '/admin/data-packages', active: false },
          { label: 'Agents', href: PAGE, active: true },
        ],
      },
    ],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

describe('AdminAgentsPage', () => {
  it('renders one row per agent with owner, reach, sharing and tokens', async () => {
    mount()
    await screen.findByText('Revenue helper')
    expect(screen.getByText('2 agents · 2 owners')).toBeInTheDocument()
    const active = within(rowOf('Revenue helper'))
    expect(active.getByRole('link', { name: 'Ada' })).toHaveAttribute('href', '/admin/users/u1')
    expect(active.getByText('Narrowed')).toBeInTheDocument()
    expect(active.getByText(/2 sources, 1 tool/)).toBeInTheDocument()
    expect(active.getByRole('link', { name: 'Finance' })).toHaveAttribute('href', '/admin/access')
    expect(active.queryByRole('button', { name: 'Revoke tokens' })).toBeNull()
    const leaver = within(rowOf('Churn digger'))
    expect(leaver.getByText('Left')).toBeInTheDocument()
    expect(leaver.getByText('Everything the owner has')).toBeInTheDocument()
    expect(leaver.getByRole('link', { name: '2' })).toHaveAttribute(
      'href',
      '/admin/tokens?user=bob%40example.com',
    )
  })

  it('warns about agents left behind by people who have left', async () => {
    mount()
    await screen.findByText('Revenue helper')
    expect(screen.getByText('1 agent belongs to people who have left')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Show only these →' })).toHaveAttribute(
      'href',
      '/admin/agents?owner=left',
    )
  })

  it('hides the warning when nobody has left', async () => {
    mount({
      'GET /api/admin/agents': () =>
        json({ ...INVENTORY, rows: [ACTIVE_AGENT], total: 1, leaver_count: 0, leaver_tokens: 0 }),
    })
    await screen.findByText('Revenue helper')
    expect(screen.queryByText(/to people who have left/)).toBeNull()
  })

  it('shows only the left-behind agents when opened with ?owner=left', async () => {
    mount({}, '/admin/agents?owner=left')
    await screen.findByText('Churn digger')
    await waitFor(() => expect(screen.queryByText('Revenue helper')).toBeNull())
  })

  it('syncs the leaver filter with ?owner=left both ways and keeps other choices', async () => {
    const router = mount({}, '/admin/agents?owner=left')
    await screen.findByText('Churn digger')
    await waitFor(() => expect(screen.queryByText('Revenue helper')).toBeNull())
    await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    await userEvent.click(screen.getByRole('button', { name: /^State/ }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Ready' }))
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(screen.getByText('State:')).toBeInTheDocument()
    await router.navigate({ to: '/admin/agents' })
    await screen.findByText('Revenue helper')
    expect(screen.getByText('Churn digger')).toBeInTheDocument()
    expect(screen.queryByText('Left behind:')).toBeNull()
    expect(screen.getByText('State:')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    await userEvent.click(screen.getByRole('button', { name: /^Left behind/ }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Left behind only' }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Left behind only' }))
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(screen.getByText('Revenue helper')).toBeInTheDocument()
    await router.navigate({ to: '/admin/agents', search: { owner: 'left' } })
    await waitFor(() => expect(screen.queryByText('Revenue helper')).toBeNull())
    expect(screen.getByText('Churn digger')).toBeInTheDocument()
    expect(screen.getByText('Left behind:')).toBeInTheDocument()
    expect(screen.getByText('State:')).toBeInTheDocument()
  })

  it('narrows the table by the search term', async () => {
    mount()
    await screen.findByText('Revenue helper')
    await userEvent.type(screen.getByLabelText('Search agents'), 'bob')
    expect(screen.queryByText('Revenue helper')).toBeNull()
    expect(screen.getByText('Churn digger')).toBeInTheDocument()
  })

  it('revokes an agent’s tokens after confirmation', async () => {
    let revoked = false
    mount({
      'POST /api/admin/agents/a2/revoke-tokens': () => {
        revoked = true
        return json({ agent_id: 'a2', revoked: 2 })
      },
    })
    await screen.findByText('Churn digger')
    await userEvent.click(
      within(rowOf('Churn digger')).getByRole('button', { name: 'Revoke tokens' }),
    )
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Revoke the tokens of “Churn digger”?')).toBeInTheDocument()
    expect(
      within(dialog).getByText(/2 live agent tokens will stop working immediately/),
    ).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Revoke tokens' }))
    await screen.findByText('Revoked 2 tokens of “Churn digger”.')
    expect(revoked).toBe(true)
  })

  it('deletes an agent after confirmation', async () => {
    mount({ 'DELETE /api/admin/agents/a1': () => new Response(null, { status: 204 }) })
    await screen.findByText('Revenue helper')
    await userEvent.click(within(rowOf('Revenue helper')).getByRole('button', { name: 'Delete' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Delete “Revenue helper”?')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete agent' }))
    await screen.findByText('Deleted “Revenue helper”.')
    expect(calls.some((c) => c.method === 'DELETE' && c.path === '/api/admin/agents/a1')).toBe(true)
  })

  it('reports a failed delete and keeps the agent', async () => {
    mount({ 'DELETE /api/admin/agents/a1': () => json({ detail: 'agent is busy' }, 409) })
    await screen.findByText('Revenue helper')
    await userEvent.click(within(rowOf('Revenue helper')).getByRole('button', { name: 'Delete' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete agent' }))
    await screen.findByText('Could not delete the agent: agent is busy')
    expect(screen.getByText('Revenue helper')).toBeInTheDocument()
  })

  describe('share requests', () => {
    const WITH_PENDING = {
      ...INVENTORY,
      rows: [ACTIVE_AGENT, LEAVER_AGENT, PENDING_AGENT],
      total: 3,
      owners: 3,
      pending_total: 2,
    }
    const withPending = { 'GET /api/admin/agents': () => json(WITH_PENDING) }

    it('opens filtered to agents with waiting requests on ?pending=1', async () => {
      mount(withPending, '/admin/agents?pending=1')
      await screen.findByText('Pipeline notes')
      await waitFor(() => expect(screen.queryByText('Revenue helper')).toBeNull())
      expect(screen.queryByText('Churn digger')).toBeNull()
      expect(screen.getByText('Waiting for approval:')).toBeInTheDocument()
    })

    it('keeps ?owner=left when pending is also set', async () => {
      mount(withPending, '/admin/agents?owner=left&pending=1')
      await screen.findByText('Left behind:')
      expect(screen.getByText('Waiting for approval:')).toBeInTheDocument()
      await waitFor(() => expect(screen.queryByText('Churn digger')).toBeNull())
    })

    it('offers a Waiting for approval facet', async () => {
      mount(withPending)
      await screen.findByText('Pipeline notes')
      await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
      await userEvent.click(screen.getByRole('button', { name: /^Waiting for approval/ }))
      await userEvent.click(screen.getByRole('checkbox', { name: 'Only these' }))
      await userEvent.click(screen.getByRole('button', { name: 'Done' }))
      expect(screen.queryByText('Revenue helper')).toBeNull()
      expect(screen.getByText('Pipeline notes')).toBeInTheDocument()
    })

    it('tells the admin how many requests wait and filters on demand', async () => {
      mount(withPending)
      await screen.findByText('Pipeline notes')
      expect(
        screen.getByText('2 requests to share an agent are waiting for you.'),
      ).toBeInTheDocument()
      await userEvent.click(screen.getByRole('button', { name: 'Show only these' }))
      await waitFor(() => expect(screen.queryByText('Revenue helper')).toBeNull())
      expect(screen.getByText('Pipeline notes')).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Show only these' })).toBeNull()
    })

    it('says so when the request queue could not be read', async () => {
      mount({ 'GET /api/admin/agents': () => json({ ...WITH_PENDING, pending_total: null }) })
      expect(
        await screen.findByText(
          "Share requests couldn't be loaded, so waiting requests aren't shown. Reload to try again.",
        ),
      ).toBeInTheDocument()
      expect(screen.queryByText(/waiting for you/)).toBeNull()
    })

    it('shows no request note when nothing waits', async () => {
      mount()
      await screen.findByText('Revenue helper')
      expect(screen.queryByText(/waiting for you/)).toBeNull()
      expect(screen.queryByText(/couldn't be loaded/)).toBeNull()
    })

    it('renders each waiting request as a block in Who can use it', async () => {
      mount(withPending)
      await screen.findByText('Pipeline notes')
      const [finance, everyone] = within(rowOf('Pipeline notes')).getAllByTestId(
        'pending-request',
      ) as [HTMLElement, HTMLElement]
      expect(within(finance).getByText('Wants to share with Finance')).toBeInTheDocument()
      expect(within(finance).getByText('Asked by Dana Novak · 6 Oct')).toBeInTheDocument()
      expect(within(finance).getByText('Draft')).toBeInTheDocument()
      expect(within(everyone).getByText('Wants to share with everyone')).toBeInTheDocument()
      expect(within(finance).getByRole('button', { name: /^Approve/ })).toBeInTheDocument()
      expect(within(finance).getByRole('button', { name: /^Decline/ })).toBeInTheDocument()
    })

    it('approves a named group without a confirmation and tells the admin', async () => {
      let body: unknown
      let refetched = 0
      mount({
        'GET /api/admin/agents': () => {
          refetched += 1
          return json(WITH_PENDING)
        },
        'PATCH /api/admin/share-requests/r1': async (req) => {
          body = await req.json()
          return json({ id: 'r1' })
        },
      })
      await screen.findByText('Pipeline notes')
      await userEvent.click(
        screen.getByRole('button', { name: 'Approve sharing “Pipeline notes” with Finance' }),
      )
      expect(
        await screen.findByText('Finance can now use “Pipeline notes”. Dana gets a notification.'),
      ).toBeInTheDocument()
      expect(body).toEqual({ decision: 'approve' })
      expect(document.querySelector('.modal-backdrop.is-open')).toBeNull()
      await waitFor(() => expect(refetched).toBeGreaterThan(1))
    })

    it('asks before letting everyone use an agent, and mentions a draft', async () => {
      let body: unknown
      mount({
        ...withPending,
        'PATCH /api/admin/share-requests/r2': async (req) => {
          body = await req.json()
          return json({ id: 'r2' })
        },
      })
      await screen.findByText('Pipeline notes')
      await userEvent.click(
        screen.getByRole('button', { name: 'Approve sharing “Pipeline notes” with everyone' }),
      )
      const dialog = await screen.findByRole('dialog', {
        name: 'Let everyone use “Pipeline notes”?',
      })
      expect(within(dialog).getByText('Let everyone use “Pipeline notes”?')).toBeInTheDocument()
      expect(
        within(dialog).getByText(
          'Every person on this instance can chat with it. It answers with Dana’s data access, limited to what they attached, and it’s still a draft.',
        ),
      ).toBeInTheDocument()
      expect(body).toBeUndefined()
      await userEvent.click(within(dialog).getByRole('button', { name: 'Let everyone use it' }))
      await screen.findByText('Everyone can now use “Pipeline notes”. Dana gets a notification.')
      expect(body).toEqual({ decision: 'approve' })
    })

    it('declines with an optional reason', async () => {
      let body: unknown
      mount({
        ...withPending,
        'PATCH /api/admin/share-requests/r1': async (req) => {
          body = await req.json()
          return json({ id: 'r1' })
        },
      })
      await screen.findByText('Pipeline notes')
      await userEvent.click(
        screen.getByRole('button', { name: 'Decline sharing “Pipeline notes” with Finance' }),
      )
      const dialog = await screen.findByRole('dialog', {
        name: 'Decline sharing “Pipeline notes” with Finance?',
      })
      await userEvent.type(
        within(dialog).getByLabelText(/Reason \(optional\) — Dana Novak sees it next to the group/),
        'Not ready yet',
      )
      await userEvent.click(within(dialog).getByRole('button', { name: 'Decline' }))
      await screen.findByText('Declined. Dana gets a notification with your reason.')
      expect(body).toEqual({ decision: 'reject', note: 'Not ready yet' })
    })

    it('treats a 404 as already decided and refreshes', async () => {
      let refetched = 0
      mount({
        'GET /api/admin/agents': () => {
          refetched += 1
          return json(WITH_PENDING)
        },
        'PATCH /api/admin/share-requests/r1': () => json({ detail: 'gone' }, 404),
      })
      await screen.findByText('Pipeline notes')
      await userEvent.click(
        screen.getByRole('button', { name: 'Approve sharing “Pipeline notes” with Finance' }),
      )
      await screen.findByText('That request was already decided or withdrawn.')
      await waitFor(() => expect(refetched).toBeGreaterThan(1))
    })

    it('reports other failures and lets the admin try again', async () => {
      mount({
        ...withPending,
        'PATCH /api/admin/share-requests/r1': () => json({ detail: 'database is down' }, 500),
      })
      await screen.findByText('Pipeline notes')
      const approve = screen.getByRole('button', {
        name: 'Approve sharing “Pipeline notes” with Finance',
      })
      await userEvent.click(approve)
      await screen.findByText(/Could not save the decision: database is down/)
      await waitFor(() => expect(approve).toBeEnabled())
    })

    it('disables the decision buttons while one is being saved', async () => {
      let release: () => void = () => {}
      mount({
        ...withPending,
        'PATCH /api/admin/share-requests/r1': () =>
          new Promise<Response>((resolve) => {
            release = () => resolve(json({ id: 'r1' }))
          }),
      })
      await screen.findByText('Pipeline notes')
      const approve = screen.getByRole('button', {
        name: 'Approve sharing “Pipeline notes” with Finance',
      })
      await userEvent.click(approve)
      await waitFor(() => expect(approve).toBeDisabled())
      expect(
        screen.getByRole('button', { name: 'Decline sharing “Pipeline notes” with everyone' }),
      ).toBeDisabled()
      release()
      await waitFor(() => expect(approve).toBeEnabled())
    })

    describe('side panel', () => {
      const HISTORY = {
        agent_id: 'a3',
        approvals_enabled: true,
        events: [
          {
            kind: 'declined',
            at: '2026-10-06T14:05:00Z',
            actor: 'Admin',
            group: 'Everyone',
            is_everyone: true,
            note: 'Too broad',
            via: 'admin',
            request_id: 'r0',
            pending: false,
          },
          {
            kind: 'approved',
            at: '2026-10-05T10:00:00Z',
            actor: 'Admin',
            group: 'Sales',
            is_everyone: false,
            note: 'Granted on the Access page',
            via: 'access_page',
            request_id: 'r9',
            pending: false,
          },
          {
            kind: 'requested',
            at: '2026-10-04T10:00:00Z',
            actor: 'Dana',
            group: 'Finance',
            is_everyone: false,
            note: null,
            via: 'share_request',
            request_id: 'r1',
            pending: true,
          },
          {
            kind: 'withdrawn',
            at: '2026-10-03T10:00:00Z',
            actor: 'Dana',
            group: 'Marketing',
            is_everyone: false,
            note: null,
            via: 'owner',
            request_id: 'r7',
            pending: false,
          },
          {
            kind: 'removed',
            at: '2026-10-02T10:00:00Z',
            actor: 'Admin',
            group: 'Ops',
            is_everyone: false,
            note: null,
            via: 'group_deleted',
            request_id: null,
            pending: false,
          },
          {
            kind: 'added',
            at: '2026-10-01T10:00:00Z',
            actor: 'Admin',
            group: 'Legal',
            is_everyone: false,
            note: null,
            via: 'access_page',
            request_id: null,
            pending: false,
          },
        ],
      }
      const historyHandler = {
        'GET /api/admin/agents/a3/sharing-history': () => json(HISTORY),
      }

      async function openPanel(extra: Record<string, Handler> = {}) {
        mount({ ...withPending, ...historyHandler, ...extra })
        await screen.findByText('Pipeline notes')
        await userEvent.click(screen.getByRole('button', { name: 'Open “Pipeline notes”' }))
        return screen.findByRole('dialog', { name: 'Pipeline notes' })
      }

      it('shows who owns the agent, what it reaches and who can use it', async () => {
        const panel = await openPanel()
        expect(within(panel).getByText('Owned by Dana Novak · Draft')).toBeInTheDocument()
        expect(within(panel).getByText('Keeps pipeline notes')).toBeInTheDocument()
        expect(within(panel).getByText('Knowledge: Sales wiki')).toBeInTheDocument()
        expect(within(panel).getByText('Tools: Chart maker')).toBeInTheDocument()
        expect(within(panel).getAllByTestId('pending-request')).toHaveLength(2)
        expect(
          within(panel).getByRole('link', { name: 'Change who can use it on Access' }),
        ).toHaveAttribute('href', '/admin/access')
      })

      it('says everything the owner can reach in plain words', async () => {
        mount({
          'GET /api/admin/agents': () =>
            json({
              ...WITH_PENDING,
              rows: [{ ...PENDING_AGENT, reach: { ...LEAVER_AGENT.reach } }],
              total: 1,
            }),
          ...historyHandler,
        })
        await screen.findByText('Pipeline notes')
        await userEvent.click(screen.getByRole('button', { name: 'Open “Pipeline notes”' }))
        const panel = await screen.findByRole('dialog', { name: 'Pipeline notes' })
        expect(within(panel).getByText('Everything Dana can reach')).toBeInTheDocument()
      })

      it('falls back to counts when names are missing', async () => {
        mount({
          'GET /api/admin/agents': () =>
            json({
              ...WITH_PENDING,
              rows: [{ ...PENDING_AGENT, reach: { ...ACTIVE_AGENT.reach } }],
              total: 1,
            }),
          ...historyHandler,
        })
        await screen.findByText('Pipeline notes')
        await userEvent.click(screen.getByRole('button', { name: 'Open “Pipeline notes”' }))
        const panel = await screen.findByRole('dialog', { name: 'Pipeline notes' })
        expect(within(panel).getByText('2 knowledge sources')).toBeInTheDocument()
        expect(within(panel).getByText('1 tool')).toBeInTheDocument()
      })

      it('lists the history in plain sentences, quoting only real reasons', async () => {
        const panel = await openPanel()
        await within(panel).findByText('Admin declined sharing with Everyone')
        expect(within(panel).getByText('“Too broad”')).toBeInTheDocument()
        expect(within(panel).getByText(/6 Oct 2026, \d\d:\d\d/)).toBeInTheDocument()
        expect(within(panel).getByText('Admin approved sharing with Sales')).toBeInTheDocument()
        expect(within(panel).queryByText(/Granted on the Access page/)).toBeNull()
        expect(within(panel).getAllByText(/on the Access page/).length).toBeGreaterThan(0)
        expect(within(panel).getByText('Dana asked to share with Finance')).toBeInTheDocument()
        expect(within(panel).getByText('Waiting')).toBeInTheDocument()
        expect(
          within(panel).getByText('Dana withdrew the request for Marketing'),
        ).toBeInTheDocument()
        expect(within(panel).getByText('Admin removed Ops')).toBeInTheDocument()
        expect(within(panel).getByText(/when the group was deleted/)).toBeInTheDocument()
        expect(within(panel).getByText('Admin added Legal')).toBeInTheDocument()
      })

      it('explains an empty history', async () => {
        const panel = await openPanel({
          'GET /api/admin/agents/a3/sharing-history': () => json({ ...HISTORY, events: [] }),
        })
        expect(
          await within(panel).findByText(
            'Nothing yet. Requests, decisions and changes will show here.',
          ),
        ).toBeInTheDocument()
      })

      it('shows a failed history without breaking the panel', async () => {
        const panel = await openPanel({
          'GET /api/admin/agents/a3/sharing-history': () => json({ detail: 'nope' }, 500),
        })
        expect(
          await within(panel).findByText(/Could not load the history: nope/),
        ).toBeInTheDocument()
        expect(within(panel).getAllByTestId('pending-request')).toHaveLength(2)
      })

      it('shows a loading state while the history loads', async () => {
        const panel = await openPanel({
          'GET /api/admin/agents/a3/sharing-history': () => new Promise<Response>(() => {}),
        })
        expect(within(panel).getByText('Loading history…')).toBeInTheDocument()
      })

      it('opens the decline dialog above the panel, not behind it', async () => {
        let body: unknown
        const panel = await openPanel({
          'PATCH /api/admin/share-requests/r1': async (req) => {
            body = await req.json()
            return json({ id: 'r1' })
          },
        })
        await userEvent.click(
          within(panel).getByRole('button', {
            name: 'Decline sharing “Pipeline notes” with Finance',
          }),
        )
        const dialog = await within(panel).findByRole('dialog', {
          name: 'Decline sharing “Pipeline notes” with Finance?',
        })
        // It lives inside the panel's own layer, so it stacks above it and the
        // panel's focus trap does not swallow its clicks.
        expect(panel.contains(dialog)).toBe(true)
        await userEvent.type(within(dialog).getByRole('textbox'), 'Later')
        await userEvent.click(within(dialog).getByRole('button', { name: 'Decline' }))
        await screen.findByText('Declined. Dana gets a notification with your reason.')
        expect(body).toEqual({ decision: 'reject', note: 'Later' })
      })

      it('asks for the Everyone confirmation inside the panel too', async () => {
        const panel = await openPanel()
        await userEvent.click(
          within(panel).getByRole('button', {
            name: 'Approve sharing “Pipeline notes” with everyone',
          }),
        )
        const dialog = await within(panel).findByRole('dialog', {
          name: 'Let everyone use “Pipeline notes”?',
        })
        expect(panel.contains(dialog)).toBe(true)
      })

      it('returns focus to the agent name when the panel closes', async () => {
        const panel = await openPanel()
        expect(panel).toBeInTheDocument()
        await userEvent.keyboard('{Escape}')
        const trigger = screen.getByRole('button', { name: 'Open “Pipeline notes”' })
        await waitFor(() => expect(trigger).toHaveFocus())
      })
    })
  })

  it('explains an empty instance', async () => {
    mount({
      'GET /api/admin/agents': () =>
        json({
          ...INVENTORY,
          rows: [],
          total: 0,
          leaver_count: 0,
          leaver_tokens: 0,
          owners: 0,
        }),
    })
    expect(await screen.findByText('No agents yet')).toBeInTheDocument()
  })
})
