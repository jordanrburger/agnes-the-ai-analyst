import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import { formatTimestamp } from '../../../patterns'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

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
  reach: {
    kind: 'narrowed',
    knowledge: 2,
    plugins: 1,
    knowledge_names: [],
    plugin_names: [],
    packages: 2,
    skills: 1,
  },
  pending_shares: [],
  shares: [{ group_id: 'g1', group: 'Finance', requirement: 'available' }],
  shares_known: true,
  live_tokens: 0,
  tokens_known: true,
  run_health_known: true,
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
  it('opens the agent drawer for a #agent-<id> deep link', async () => {
    mount({}, `${PAGE}#agent-${ACTIVE_AGENT.id}`)
    expect(await screen.findByRole('dialog', { name: ACTIVE_AGENT.name })).toBeInTheDocument()
  })

  it('renders one row per agent with owner, reach, sharing and tokens', async () => {
    mount()
    await screen.findByText('Revenue helper')
    expect(screen.getByText('2 agents · 2 owners')).toBeInTheDocument()
    const active = within(rowOf('Revenue helper'))
    expect(active.getByRole('link', { name: 'Ada' })).toHaveAttribute('href', '/admin/users/u1')
    expect(active.getByText('Only what Ada attached: 2 data sources, 1 skill')).toBeInTheDocument()
    expect(active.getByRole('link', { name: 'Finance' })).toHaveAttribute('href', '/admin/access')
    expect(active.queryByRole('button', { name: 'Revoke tokens' })).toBeNull()
    const leaver = within(rowOf('Churn digger'))
    expect(leaver.getByText('Deactivated')).toBeInTheDocument()
    expect(leaver.getByText('Everything Bob can reach')).toBeInTheDocument()
    expect(leaver.getByRole('link', { name: '2' })).toHaveAttribute(
      'href',
      '/admin/tokens?user=bob%40example.com',
    )
  })

  it('warns about agents left behind by people who have left', async () => {
    mount()
    await screen.findByText('Revenue helper')
    expect(screen.getByText('1 agent belongs to people who have left')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Show only these' })).toHaveAttribute(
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
    await userEvent.click(screen.getByRole('checkbox', { name: 'Unavailable' }))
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
    await userEvent.click(
      within(rowOf('Revenue helper')).getByRole('button', {
        name: 'More actions for “Revenue helper”',
      }),
    )
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Delete “Revenue helper”?')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete agent' }))
    await screen.findByText('Deleted “Revenue helper”.')
    expect(calls.some((c) => c.method === 'DELETE' && c.path === '/api/admin/agents/a1')).toBe(true)
  })

  it("transfers a leaver's agent to a colleague picked by name", async () => {
    let sent: unknown = null
    mount({
      'GET /api/users': () =>
        json([{ id: 'u9', email: 'cyril@example.com', name: 'Cyril Dvorak', role: 'analyst' }]),
      'POST /api/admin/agents/a2/transfer-ownership': async (req) => {
        sent = await req.json()
        return json({
          agent_id: 'a2',
          owner_id: 'u9',
          owner_name: 'Cyril Dvorak',
          slug: 'churn-digger',
          previous_owner_id: 'u2',
          revoked_tokens: 2,
          shared_groups: 0,
        })
      },
    })
    await screen.findByText('Churn digger')
    await userEvent.click(
      within(rowOf('Churn digger')).getByRole('button', {
        name: 'More actions for “Churn digger”',
      }),
    )
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Transfer ownership…' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Transfer “Churn digger”?')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Transfer' })).toBeDisabled()
    await userEvent.type(within(dialog).getByRole('combobox'), 'cyr')
    await userEvent.click(await screen.findByRole('option', { name: /Cyril Dvorak/ }))
    expect(
      within(dialog).getByText('Its 2 live agent tokens stop working. Cyril can make new ones.'),
    ).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Transfer' }))
    await screen.findByText('“Churn digger” now belongs to Cyril Dvorak.')
    expect(sent).toEqual({ new_owner_user_id: 'u9' })
  })

  it('reports a failed delete and keeps the agent', async () => {
    mount({ 'DELETE /api/admin/agents/a1': () => json({ detail: 'agent is busy' }, 409) })
    await screen.findByText('Revenue helper')
    await userEvent.click(
      within(rowOf('Revenue helper')).getByRole('button', {
        name: 'More actions for “Revenue helper”',
      }),
    )
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete agent' }))
    await screen.findByText('Could not delete the agent: agent is busy')
    expect(screen.getByText('Revenue helper')).toBeInTheDocument()
  })

  describe('one vocabulary with /agents', () => {
    const DEFAULT_AGENT = {
      ...ACTIVE_AGENT,
      id: 'a9',
      name: 'Default',
      slug: 'default',
      role: '',
      is_default: true,
      reach: { kind: 'all', knowledge: 0, plugins: 0, knowledge_names: [], plugin_names: [] },
      shares: [],
    }
    const health = (state: string, attention = 0) => ({
      state,
      runs_7d: 6,
      failed_7d: state === 'failing' ? 2 : 0,
      last_run_at: '2026-10-11T08:00:00Z',
      owner_notified: attention > 0,
      failed: state === 'failing',
    })
    const inventory = (rows: unknown[]) => ({
      'GET /api/admin/agents': () => json({ ...INVENTORY, rows, total: rows.length }),
    })

    it('names the built-in agent after the instance', async () => {
      mount(inventory([DEFAULT_AGENT, ACTIVE_AGENT]))
      expect(await screen.findByRole('button', { name: 'Open “Agnes”' })).toBeInTheDocument()
      expect(screen.queryByText('Default')).toBeNull()
      expect(screen.queryByText(/The plain chat/)).toBeNull()
      expect(
        within(rowOf('Agnes')).getByText('Built in · every chat starts here'),
      ).toBeInTheDocument()
    })

    it('shows run status in the /agents words and keeps a settled agent quiet', async () => {
      mount(
        inventory([
          { ...ACTIVE_AGENT, run_health: health('ok') },
          { ...LEAVER_AGENT, run_health: health('failing'), failed: true },
          {
            ...PENDING_AGENT,
            status: 'ready',
            pending_shares: [],
            run_health: health('stuck', 1),
            asking: 1,
            failed: true,
            stuck: true,
          },
        ]),
      )
      await screen.findByText('Revenue helper')
      expect(within(rowOf('Revenue helper')).queryByText('Ready')).toBeNull()
      expect(within(rowOf('Churn digger')).getByText('Failed')).toBeInTheDocument()
      expect(within(rowOf('Pipeline notes')).getByText('Needs owner')).toBeInTheDocument()
    })

    it('says the built-in agent stays with the account in body text, not as a number column', async () => {
      mount(inventory([DEFAULT_AGENT, ACTIVE_AGENT]))
      const note = await screen.findByText('Built in · stays with the account')
      expect(note.closest('td')).not.toHaveClass('num')
    })

    it('does not call an agent Failed once its owner marked the failure handled', async () => {
      mount(inventory([{ ...LEAVER_AGENT, run_health: { ...health('failing'), failed: false } }]))
      await screen.findByText('Churn digger')
      expect(within(rowOf('Churn digger')).queryByText('Failed')).toBeNull()
    })

    it('shows no status where run outcomes are not recorded', async () => {
      mount(inventory([{ ...ACTIVE_AGENT, run_health: null, run_health_known: false }]))
      await userEvent.click(await screen.findByRole('button', { name: 'Open “Revenue helper”' }))
      const panel = await screen.findByRole('dialog', { name: 'Revenue helper' })
      expect(within(panel).getByText('Owned by Ada')).toBeInTheDocument()
      expect(within(panel).queryByText(/Ready/)).toBeNull()
    })

    it('puts Draft on a draft’s role line and keeps its status slot for run health', async () => {
      mount(
        inventory([
          { ...PENDING_AGENT, pending_shares: [], run_health: null },
          { ...PENDING_AGENT, id: 'a4', name: 'Bare draft', role: '', pending_shares: [] },
          {
            ...PENDING_AGENT,
            id: 'a5',
            name: 'Failing draft',
            pending_shares: [],
            run_health: health('failing'),
            failed: true,
          },
        ]),
      )
      await screen.findByText('Pipeline notes')
      expect(
        within(rowOf('Pipeline notes')).getByText('Draft · Keeps pipeline notes'),
      ).toBeInTheDocument()
      expect(rowOf('Pipeline notes').querySelector('.status-mark')).toBeNull()
      expect(within(rowOf('Bare draft')).getByText('Draft')).toBeInTheDocument()
      expect(rowOf('Failing draft').querySelector('.status-mark')).toHaveTextContent('Failed')
    })

    it('says it could not open a linked built-in agent, which the list leaves out', async () => {
      mount(inventory([ACTIVE_AGENT]), `${PAGE}#agent-a9`)
      await screen.findByText('Revenue helper')
      expect(
        await screen.findByText("We couldn't open that agent. It may have been deleted."),
      ).toBeInTheDocument()
    })

    it('says so when a linked agent is not on the instance', async () => {
      mount({}, `${PAGE}#agent-gone`)
      await screen.findByText('Revenue helper')
      expect(
        await screen.findByText("We couldn't open that agent. It may have been deleted."),
      ).toBeInTheDocument()
      expect(screen.queryByRole('dialog', { name: 'Revenue helper' })).toBeNull()
    })

    it('keeps Delete behind the row menu, never as a visible button', async () => {
      mount()
      await screen.findByText('Revenue helper')
      expect(within(rowOf('Revenue helper')).queryByRole('button', { name: 'Delete' })).toBeNull()
    })

    it('shows what an agent reaches as resource chips grouped like /agents', async () => {
      mount(
        inventory([
          {
            ...ACTIVE_AGENT,
            reach: {
              ...ACTIVE_AGENT.reach,
              tables_mode: 'all',
              plugins_mode: 'selected',
              connections_mode: 'selected',
              memory_mode: 'selected',
              items: [
                { type: 'collection', name: 'Close checklist' },
                { type: 'skill', name: 'sql-helper' },
                { type: 'connection', name: 'Keboola' },
              ],
            },
          },
        ]),
      )
      await screen.findByText('Revenue helper')
      handlers.set('GET /api/admin/agents/a1/sharing-history', () =>
        json({ agent_id: 'a1', approvals_enabled: true, events: [] }),
      )
      await userEvent.click(screen.getByRole('button', { name: 'Open “Revenue helper”' }))
      const panel = await screen.findByRole('dialog', { name: 'Revenue helper' })
      expect(within(panel).getByRole('list', { name: 'Data packages' })).toHaveTextContent(
        'All Ada can reach',
      )
      expect(within(panel).getByRole('list', { name: 'Files' })).toHaveTextContent(
        'Close checklist',
      )
      expect(within(panel).getByRole('list', { name: 'Skills' })).toHaveTextContent('sql-helper')
      expect(within(panel).getByRole('list', { name: 'Connections' })).toHaveTextContent('Keboola')
      expect(within(panel).queryByRole('list', { name: 'Memory' })).toBeNull()
      expect(within(panel).getByText('Data: anything Ada can reach')).toBeInTheDocument()
      expect(within(panel).getByText('Files and skills: Ada’s access')).toBeInTheDocument()
      expect(within(panel).getByText('Connections: sign in as you')).toBeInTheDocument()
    })

    it('shows a connection that uses the owner’s account as a calm chip with one sentence', async () => {
      mount(
        inventory([
          {
            ...ACTIVE_AGENT,
            reach: {
              ...ACTIVE_AGENT.reach,
              tables_mode: 'selected',
              plugins_mode: 'selected',
              connections_mode: 'selected',
              memory_mode: 'selected',
              items: [{ type: 'connection', name: 'Keboola', acts_as_owner: true }],
            },
          },
        ]),
      )
      handlers.set('GET /api/admin/agents/a1/sharing-history', () =>
        json({ agent_id: 'a1', approvals_enabled: true, events: [] }),
      )
      await userEvent.click(await screen.findByRole('button', { name: 'Open “Revenue helper”' }))
      const panel = await screen.findByRole('dialog', { name: 'Revenue helper' })
      expect(within(panel).getByRole('list', { name: 'Connections' })).toHaveTextContent(
        'Keboolaas Ada',
      )
      expect(
        within(panel).getByText(
          'Keboola uses Ada’s account: anything you change through this agent happens under Ada’s account.',
        ),
      ).toBeInTheDocument()
      expect(within(panel).getByText('Connections: Ada’s access')).toBeInTheDocument()
    })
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

    it('no longer carries a note or a shortcut for the waiting requests', async () => {
      mount(withPending)
      await screen.findByText('Pipeline notes')
      expect(screen.queryByText(/waiting for you/)).toBeNull()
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

    it('marks an agent with waiting requests with a chip, without row actions', async () => {
      mount(withPending)
      await screen.findByText('Pipeline notes')
      const row = within(rowOf('Pipeline notes'))
      const chip = row.getByRole('link', { name: /^Waiting for approval/ })
      expect(chip).toHaveAttribute('href', '/admin/agents/requests#request-r1')
      expect(chip).toHaveAttribute('title', expect.stringContaining('Finance'))
      expect(row.queryByTestId('pending-request')).toBeNull()
      expect(row.queryByRole('button', { name: /^Approve/ })).toBeNull()
      expect(row.queryByRole('button', { name: /^Decline/ })).toBeNull()
      expect(within(rowOf('Revenue helper')).queryByText(/^Waiting for approval/)).toBeNull()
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
        expect(within(panel).getByText('Skills and connections: Chart maker')).toBeInTheDocument()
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
        expect(within(panel).getByText('1 skill or connection')).toBeInTheDocument()
      })

      it('lists the history in plain sentences, quoting only real reasons', async () => {
        const panel = await openPanel()
        await within(panel).findByText('Admin declined sharing with Everyone')
        expect(within(panel).getByText('“Too broad”')).toBeInTheDocument()
        expect(within(panel).getByText(formatTimestamp('2026-10-06T14:05:00Z'))).toBeInTheDocument()
        expect(within(panel).getByText('Admin approved sharing with Sales')).toBeInTheDocument()
        expect(within(panel).queryByText(/Granted on the Access page/)).toBeNull()
        expect(within(panel).getAllByText(/on the Access page/).length).toBeGreaterThan(0)
        expect(within(panel).getByText('Dana asked to share with Finance')).toBeInTheDocument()
        expect(
          within(panel).getByText('Dana asked to share with Finance').closest('li'),
        ).toHaveTextContent('Waiting for approval')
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
          await within(panel).findByText(
            /Couldn't load the history\. Something went wrong on the server/,
          ),
        ).toBeInTheDocument()
        expect(within(panel).getAllByTestId('pending-request')).toHaveLength(2)
      })

      it('shows a loading state while the history loads', async () => {
        const panel = await openPanel({
          'GET /api/admin/agents/a3/sharing-history': () => new Promise<Response>(() => {}),
        })
        expect(within(panel).getByText('Loading history…')).toBeInTheDocument()
      })

      it('points waiting requests to the Requests tab instead of deciding in place', async () => {
        const panel = await openPanel()
        expect(within(panel).queryByRole('button', { name: /^Approve/ })).toBeNull()
        expect(within(panel).queryByRole('button', { name: /^Decline/ })).toBeNull()
        const links = within(panel).getAllByRole('link', { name: /^Review request to share/ })
        expect(links).toHaveLength(2)
        expect(links[0]!.getAttribute('href')).toMatch(/^\/admin\/agents\/requests#request-/)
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
