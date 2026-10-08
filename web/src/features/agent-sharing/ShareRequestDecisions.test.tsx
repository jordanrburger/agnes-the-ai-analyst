import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { ShareRequestDecisions, type ShareRequestDecisionsProps } from './ShareRequestDecisions'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const NOW = new Date('2026-10-08T12:00:00Z')
const ago = (ms: number) => new Date(NOW.getTime() - ms).toISOString()
const H = 3_600_000

const request = (
  id: string,
  group: string,
  createdAt: string,
  extra: Record<string, unknown> = {},
) => ({
  request_id: id,
  group_id: `g-${id}`,
  group,
  requested_by_email: 'dana@example.com',
  requested_by_owner: true,
  is_everyone: false,
  member_count: 12,
  created_at: createdAt,
  ...extra,
})

const REACH = {
  kind: 'narrowed',
  knowledge: 2,
  plugins: 3,
  knowledge_names: ['Ledger', 'Close checklist'],
  plugin_names: ['SQL', 'CSV', 'Slack'],
  packages: 1,
  collections: 1,
  memory_domains: 0,
  skills: 2,
  connections: 1,
  tables_mode: 'selected',
  plugins_mode: 'selected',
  connections_mode: 'selected',
  memory_mode: 'selected',
}

const agent = (id: string, name: string, ownerName: string, requests: unknown[], extra = {}) => ({
  id,
  name,
  slug: id,
  role: 'Checks the books',
  status: 'ready',
  is_default: false,
  owner_id: `u-${id}`,
  owner_email: `${ownerName.split(' ')[0]!.toLowerCase()}@example.com`,
  owner_name: ownerName,
  owner_state: 'active',
  reach: REACH,
  pending_shares: requests,
  shares: [],
  shares_known: true,
  live_tokens: 0,
  tokens_known: true,
  updated_at: null,
  ...extra,
})

const LONG_NAME = 'Quarterly EMEA revenue reconciliation for the whole finance organisation'

let inventory: { rows: ReturnType<typeof agent>[]; pending_total: number | null }
let decided: { id: string; body: unknown }[]
let failWith: number | null
let failDetail = 'nope'
let historyEvents: unknown[] = []
let preview: (agentId: string, groupId: string) => Response
let members: unknown[] | number = []

const item = (extra: Record<string, unknown>) => ({
  type: 'data_package',
  area: 'data',
  id: 'p1',
  name: 'Finance data',
  detail: '3 tables',
  tables: ['gl_entries', 'gl_accounts', 'fx_rates'],
  table_count: 3,
  href: '/catalog/p/finance',
  acts_as_owner: null,
  can_change_data: null,
  group_has: false,
  catalog_slug: null,
  has_icon: false,
  ...extra,
})

const previewFor = (extra: Record<string, unknown> = {}) => ({
  agent_id: 'a1',
  group_id: 'g-r1',
  group_name: 'Finance',
  is_everyone: false,
  items: [
    item({}),
    item({
      type: 'connection',
      area: 'connections',
      id: 'c1',
      name: 'Tracker',
      detail: '2 tools',
      href: null,
      acts_as_owner: true,
      can_change_data: true,
      group_has: true,
    }),
    item({
      type: 'connection',
      area: 'connections',
      id: 'c2',
      name: 'Keboola',
      detail: '1 tool',
      href: '/connections/c2',
      group_has: true,
      catalog_slug: 'keboola-eu-aws',
      has_icon: true,
    }),
  ],
  everything_areas: [],
  truncated: {},
  area_counts: {
    data: { total: 1, new: 1, has: 0, unknown: 0 },
    connections: { total: 2, new: 0, has: 2, unknown: 0 },
  },
  unresolved_areas: [],
  other_access: [],
  owner_only_connections: [],
  flags: ['acts_as_owner', 'can_change_data', 'new_for_group'],
  ...extra,
})

function freshInventory() {
  return {
    approvals_enabled: true,
    pending_total: 4,
    rows: [
      agent('a1', 'Monthly close checker', 'Dana Novak', [
        request('r1', 'Finance', ago(75 * H)),
        request('r2', 'Sales', ago(5 * H)),
      ]),
      agent(
        'a2',
        'Partner deal-desk',
        'Ada Lovelace',
        [
          request('r3', 'Everyone', ago(30 * H), {
            is_everyone: true,
            member_count: 214,
            requested_by_email: 'ada@example.com',
          }),
        ],
        {
          reach: {
            ...REACH,
            knowledge: 0,
            plugins: 0,
            packages: 0,
            collections: 0,
            skills: 0,
            connections: 0,
            tables_mode: 'all',
            connections_mode: 'all',
          },
        },
      ),
      agent(
        'a3',
        LONG_NAME,
        'Max Weber',
        [
          request('r4', 'Ops', ago(0.5 * H), {
            requested_by_owner: false,
            requested_by_email: 'lea@example.com',
            member_count: 1,
          }),
        ],
        {
          status: 'draft',
          owner_state: 'deactivated',
          owner_email: 'max@example.com',
          reach: {
            ...REACH,
            knowledge: 0,
            plugins: 0,
            packages: 0,
            collections: 0,
            skills: 0,
            connections: 0,
          },
        },
      ),
    ],
    total: 3,
    leaver_count: 0,
    leaver_tokens: 0,
    owners: 3,
  }
}

const toasts: string[] = []

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
  inventory = freshInventory()
  decided = []
  failWith = null
  failDetail = 'nope'
  historyEvents = []
  preview = () => json(previewFor())
  members = []
  toasts.length = 0
  vi.stubGlobal('appToast', (opts: { msg: string }) => toasts.push(opts.msg))
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const { pathname } = new URL(req.url)
    if (req.method === 'GET' && pathname === '/api/admin/agents') return json(inventory)
    if (req.method === 'GET' && pathname.endsWith('/sharing-history'))
      return json({ events: historyEvents })
    if (req.method === 'GET' && pathname.endsWith('/share-preview'))
      return preview(pathname.split('/')[4]!, new URL(req.url).searchParams.get('group_id')!)
    if (req.method === 'GET' && /^\/api\/admin\/groups\/[^/]+\/members$/.test(pathname))
      return typeof members === 'number' ? json({ detail: 'down' }, members) : json(members)
    if (req.method === 'PATCH' && pathname.startsWith('/api/admin/share-requests/')) {
      if (failWith) return json({ detail: failDetail }, failWith)
      const id = pathname.split('/').pop()!
      decided.push({ id, body: await req.json() })
      for (const row of inventory.rows)
        row.pending_shares = row.pending_shares.filter(
          (p) => (p as { request_id: string }).request_id !== id,
        )
      return json({ id })
    }
    return json({ detail: `unhandled ${req.method} ${pathname}` }, 500)
  })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

function mount(props: ShareRequestDecisionsProps = {}, hash = '') {
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Admin', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/',
    routes: [],
  }
  const root = createRootRoute({ component: Outlet })
  const page = createRoute({
    getParentRoute: () => root,
    path: '/',
    component: () => <ShareRequestDecisions {...props} />,
  })
  const router = createRouter({
    routeTree: root.addChildren([page]),
    context: { api, bootstrap },
    history: createMemoryHistory({ initialEntries: [hash ? `/#${hash}` : '/'] }),
  })
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RouterProvider router={router as never} />
    </QueryClientProvider>,
  )
}

const findConfirm = async () => (await screen.findAllByRole('dialog')).at(-1)!
const approveFrom = async (panel: HTMLElement, name: string) => {
  await userEvent.click(within(panel).getByRole('button', { name }))
  const confirm = await findConfirm()
  await userEvent.click(within(confirm).getByRole('button', { name: 'Approve' }))
}
const bodyRows = () => screen.getAllByRole('row', { hidden: true }).slice(1)
const rows = async () => {
  await screen.findByTestId('request-summary')
  return bodyRows()
}

describe('ShareRequestDecisions list', () => {
  it('shows one row per request, oldest first, agent first, with who and waiting time', async () => {
    mount()
    const list = await rows()
    expect(list.map((r) => r.querySelector('td')?.querySelector('button')?.textContent)).toEqual([
      'Monthly close checker',
      'Partner deal-desk',
      'Monthly close checker',
      LONG_NAME,
    ])
    const [finance, everyone, sales, ops] = list as [
      HTMLElement,
      HTMLElement,
      HTMLElement,
      HTMLElement,
    ]
    expect(screen.getAllByRole('columnheader').map((h) => h.textContent)).toEqual([
      'Agent',
      'Share with',
      "What's new",
      'Risk',
      'Waiting',
    ])
    expect(within(finance).getByText('Finance')).toBeInTheDocument()
    expect(within(finance).getByText('12 people')).toBeInTheDocument()
    expect(within(finance).getByText('Dana Novak · Ready')).toBeInTheDocument()
    expect(within(finance).getByText('3 days')).toBeInTheDocument()
    expect(
      within(finance).getByText('1 package, 1 collection, 2 skills, 1 connection'),
    ).toBeInTheDocument()
    expect(within(everyone).getByText('214 people')).toBeInTheDocument()
    expect(within(everyone).getByText('1 day')).toBeInTheDocument()
    expect(within(sales).getByText('5 h')).toBeInTheDocument()
    expect(within(ops).getByText('<1 h')).toBeInTheDocument()
    expect(within(ops).getByText('1 person')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Approve/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /^Decline/ })).toBeNull()
  })

  it('shows the right risk and news text for each state', async () => {
    mount()
    const [finance, everyone, , ops] = (await rows()) as [
      HTMLElement,
      HTMLElement,
      HTMLElement,
      HTMLElement,
    ]
    expect(within(finance).queryByText('Draft', { selector: '.rq-risk' })).toBeNull()
    expect(within(finance).queryByText('Nothing attached')).toBeNull()
    expect(within(finance).getByText('–')).toBeInTheDocument()
    // Everyone is the Share with column's job, not a risk.
    expect(within(everyone).queryByText('Everyone', { selector: '.rq-risk' })).toBeNull()
    expect(within(everyone).getByText('All data, all connections')).toBeInTheDocument()
    expect(within(ops).getByText('Draft', { selector: '.rq-risk' })).toBeInTheDocument()
    expect(within(ops).getByText('Owner deactivated')).toBeInTheDocument()
    expect(within(ops).getByText('Nothing attached')).toBeInTheDocument()
  })

  it('says who asked only when it is not the owner, and gives a long name a tooltip', async () => {
    mount()
    const [finance, , , ops] = (await rows()) as [
      HTMLElement,
      HTMLElement,
      HTMLElement,
      HTMLElement,
    ]
    expect(within(finance).queryByText(/Asked by/)).toBeNull()
    expect(
      within(ops).getByText('Max Weber · Draft · Asked by lea@example.com'),
    ).toBeInTheDocument()
    expect(within(ops).getByRole('button', { name: /Review “Quarterly/ })).toHaveAttribute(
      'title',
      LONG_NAME,
    )
  })

  it('summarises the list', async () => {
    mount()
    await rows()
    expect(screen.getByTestId('request-summary')).toHaveTextContent(
      '4 waiting · oldest 3 days · 1 for everyone',
    )
  })

  it('filters with the search box and the facets, like All agents', async () => {
    mount()
    await rows()
    expect(screen.getByRole('group', { name: 'Search and filter requests' })).toBeInTheDocument()
    expect(screen.queryByRole('radiogroup', { name: 'Filter requests' })).toBeNull()

    await userEvent.type(screen.getByLabelText('Search requests'), 'ada')
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('Partner deal-desk')).toBeInTheDocument()
    await userEvent.clear(screen.getByLabelText('Search requests'))
    expect(bodyRows()).toHaveLength(4)

    await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    await userEvent.click(screen.getByRole('button', { name: /^Risk/ }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Draft agent' }))
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText(LONG_NAME)).toBeInTheDocument()
  })

  it('filters by audience and by waiting over 2 days', async () => {
    mount()
    await rows()
    await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    await userEvent.click(screen.getByRole('button', { name: /^Shared with/ }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Everyone' }))
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('Partner deal-desk')).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Edit filter — Shared with: Everyone' }),
    ).toBeInTheDocument()
  })

  it('filters by waiting over 2 days', async () => {
    mount()
    await rows()
    await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    await userEvent.click(screen.getByRole('button', { name: /^Waiting time/ }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'More than 2 days' }))
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('Dana Novak · Ready')).toBeInTheDocument()
  })

  it('has a calm empty filtered state', async () => {
    mount()
    await rows()
    await userEvent.type(screen.getByLabelText('Search requests'), 'zzzz')
    expect(await screen.findByText('No requests match these filters.')).toBeInTheDocument()
  })

  it('narrows to one agent with agentId and one asker with requestedBy', async () => {
    mount({ agentId: 'a1' })
    expect(await rows()).toHaveLength(2)
    expect(screen.queryByText('Partner deal-desk')).toBeNull()
  })

  it('narrows to one asker with requestedBy', async () => {
    mount({ requestedBy: 'ADA@example.com' })
    const list = await rows()
    expect(list).toHaveLength(1)
    expect(within(list[0]!).getByText('Partner deal-desk')).toBeInTheDocument()
  })

  it('says nothing waits when the filter matches no request', async () => {
    mount({ agentId: 'nope' })
    expect(await screen.findByText('Nothing is waiting for you.')).toBeInTheDocument()
  })
})

describe('ShareRequestDecisions review', () => {
  it('opens the review when a row is clicked', async () => {
    mount()
    const [finance] = await rows()
    await userEvent.click(within(finance!).getByText('12 people'))
    const panel = await screen.findByRole('dialog')
    expect(within(panel).getByText('Let Finance use Monthly close checker?')).toBeInTheDocument()
    expect(within(panel).getByText('Dana Novak asked · 3 days ago')).toBeInTheDocument()
    expect(within(panel).getByText('12 people')).toBeInTheDocument()
    expect(await within(panel).findByText('What they’d get')).toBeInTheDocument()
    expect(within(panel).getByText('through Dana’s access')).toBeInTheDocument()
    const items = within(panel).getAllByTestId('share-item')
    expect(items).toHaveLength(3)
    expect(within(items[0]!).queryByText('Data package')).toBeNull()
    expect(within(items[0]!).getByRole('link', { name: 'Finance data' })).toHaveAttribute(
      'href',
      '/catalog/p/finance',
    )
    // A package says only how many tables it holds; the names are in a tooltip.
    expect(items[0]).toHaveTextContent('3 tables')
    expect(items[0]).not.toHaveTextContent('gl_entries')
    expect(within(items[0]!).getByText('New')).toBeInTheDocument()
    // Risky rows come first inside an area.
    expect(within(items[1]!).getByText('Tracker')).toBeInTheDocument()
    expect(within(items[1]!).getByText('As Dana')).toBeInTheDocument()
    expect(within(items[1]!).getByText('Changes data')).toBeInTheDocument()
    expect(within(items[1]!).getByText('Has it')).toBeInTheDocument()
    expect(within(panel).getByTestId('area-data')).toHaveTextContent('Data · 1')
    expect(within(panel).getByTestId('area-connections')).toHaveTextContent('Connections · 2')
    expect(within(panel).getByTestId('review-flags')).toHaveTextContent('Tracker acts as Dana')
    expect(within(panel).getByTestId('review-flags')).toHaveTextContent('Tracker can change data')
    expect(within(panel).getByTestId('review-new')).toHaveTextContent('1 of 3 is new for Finance')
    expect(within(panel).getByText('About the agent')).toBeInTheDocument()
    expect(within(panel).getByText('Dana gets a notification either way.')).toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Approve…' })).toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Decline…' })).toBeInTheDocument()
    expect(within(panel).getByText('Also waiting for this agent')).toBeInTheDocument()
  })

  it('shows a catalog logo for a connection and a neutral tile for one without', async () => {
    mount()
    const [finance] = await rows()
    await userEvent.click(within(finance!).getByText('12 people'))
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('What they’d get')
    const [, tracker, keboola] = within(panel).getAllByTestId('share-item') as [
      HTMLElement,
      HTMLElement,
      HTMLElement,
    ]
    const logo = keboola.querySelector('[data-logo="image"] img')
    expect(logo).toHaveAttribute('src', '/static/icons/mcp/keboola-eu-aws.svg')
    expect(tracker.querySelector('[data-logo="monogram"]')).toBeNull()
    expect(tracker.querySelector('img')).toBeNull()
    expect(tracker.querySelector('[data-kind-tile="group"] svg')).not.toBeNull()
  })

  it('says how much is new for the group under the attention list', async () => {
    mount()
    const [finance] = await rows()
    await userEvent.click(within(finance!).getByText('12 people'))
    const panel = await screen.findByRole('dialog')
    const line = await within(panel).findByTestId('review-new')
    expect(line).toHaveTextContent('1 of 3 is new for Finance')
    expect(within(panel).queryByText(/Opens \d+ thing/)).toBeNull()
  })

  it('opens the review from the keyboard', async () => {
    mount()
    await rows()
    const button = screen.getByRole('button', {
      name: 'Review “Monthly close checker” for Finance',
    })
    button.focus()
    await userEvent.keyboard('{Enter}')
    expect(await screen.findByText('Let Finance use Monthly close checker?')).toBeInTheDocument()
  })

  it('names what an everyone request opens up', async () => {
    preview = () =>
      json(
        previewFor({
          is_everyone: true,
          items: previewFor().items.map((i) => ({ ...i, group_has: null })),
          everything_areas: ['data'],
          flags: ['everyone', 'all_data'],
        }),
      )
    mount()
    const list = await rows()
    await userEvent.click(within(list[1]!).getByText('214 people'))
    const panel = await screen.findByRole('dialog')
    expect(within(panel).getByText('Let everyone use Partner deal-desk?')).toBeInTheDocument()
    expect(await within(panel).findByText('All of Ada’s data')).toBeInTheDocument()
    expect(within(panel).getByTestId('review-flags')).toHaveTextContent(
      'The list below is today’s. It grows whenever Ada gets more access.',
    )
    expect(within(panel).getByTestId('review-flags')).toHaveTextContent(
      'Everyone on the instance gets it',
    )
    // Everyone has no list of people, only the count and a way to the People page.
    const people = within(panel).getByRole('link', { name: '214 people · People ›' })
    expect(people).toHaveAttribute('href', '/admin/users')
    // New / Has it is per group, so nothing is said for Everyone.
    expect(within(panel).queryByText('New')).toBeNull()
    expect(within(panel).queryByTestId('review-new')).toBeNull()
    expect(within(panel).getByRole('button', { name: 'Approve…' })).toBeInTheDocument()
  })

  it('switches to the agent’s other waiting request', async () => {
    mount()
    const [finance] = await rows()
    await userEvent.click(within(finance!).getByText('12 people'))
    const panel = await screen.findByRole('dialog')
    await userEvent.click(within(panel).getByRole('button', { name: /^Sales/ }))
    expect(await screen.findByText('Let Sales use Monthly close checker?')).toBeInTheDocument()
  })

  it('opens the review for #request-<id>', async () => {
    mount({}, 'request-r2')
    expect(await screen.findByText('Let Sales use Monthly close checker?')).toBeInTheDocument()
  })

  it('says so when the linked request was already decided', async () => {
    mount({}, 'request-gone')
    await rows()
    await waitFor(() => expect(toasts).toContain('That request was already decided or withdrawn.'))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('approves a named group, advances to the next request of the agent, then closes', async () => {
    const onDecided = vi.fn()
    mount({ onDecided })
    const [finance] = await rows()
    await userEvent.click(within(finance!).getByText('12 people'))
    let panel = await screen.findByRole('dialog')
    await approveFrom(panel, 'Approve…')
    await waitFor(() => expect(onDecided).toHaveBeenCalledWith('r1', 'approve'))
    expect(decided[0]).toMatchObject({ id: 'r1', body: { decision: 'approve' } })
    expect(toasts).toContain(
      'Finance can now use “Monthly close checker”. Dana gets a notification.',
    )
    expect(await screen.findByText('Let Sales use Monthly close checker?')).toBeInTheDocument()
    await waitFor(() => expect(bodyRows()).toHaveLength(3))

    panel = await screen.findByRole('dialog')
    await approveFrom(panel, 'Approve…')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(bodyRows()).toHaveLength(2)
  })

  it('asks before approving for everyone', async () => {
    mount()
    const list = await rows()
    await userEvent.click(within(list[1]!).getByText('214 people'))
    const panel = await screen.findByRole('dialog')
    await userEvent.click(within(panel).getByRole('button', { name: 'Approve…' }))
    const confirm = await findConfirm()
    expect(within(confirm).getByText('Approve for everyone?')).toBeInTheDocument()
    expect(decided).toHaveLength(0)
    await userEvent.click(within(confirm).getByRole('button', { name: 'Approve' }))
    await waitFor(() => expect(decided[0]).toMatchObject({ id: 'r3' }))
  })

  it('declines with a reason from the footer', async () => {
    const onDecided = vi.fn()
    mount({ onDecided })
    const list = await rows()
    await userEvent.click(within(list[3]!).getByText('1 person'))
    const panel = await screen.findByRole('dialog')
    await userEvent.click(within(panel).getByRole('button', { name: 'Decline…' }))
    const confirm = await findConfirm()
    await userEvent.type(within(confirm).getByRole('textbox'), 'Not yet')
    await userEvent.click(within(confirm).getByRole('button', { name: 'Decline' }))
    await waitFor(() => expect(onDecided).toHaveBeenCalledWith('r4', 'reject'))
    expect(decided[0]).toMatchObject({ id: 'r4', body: { decision: 'reject', note: 'Not yet' } })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('handles an already-decided request (404) by closing and refreshing', async () => {
    mount()
    const [finance] = await rows()
    await userEvent.click(within(finance!).getByText('12 people'))
    const panel = await screen.findByRole('dialog')
    failWith = 404
    await approveFrom(panel, 'Approve…')
    await waitFor(() => expect(toasts).toContain('That request was already decided or withdrawn.'))
  })

  it('keeps the review open and says nothing changed when saving fails', async () => {
    const onDecided = vi.fn()
    mount({ onDecided })
    const [finance] = await rows()
    await userEvent.click(within(finance!).getByText('12 people'))
    const panel = await screen.findByRole('dialog')
    failWith = 500
    await approveFrom(panel, 'Approve…')
    await waitFor(() => expect(toasts.some((t) => t.includes('Nothing was changed'))).toBe(true))
    expect(onDecided).not.toHaveBeenCalled()
    expect(screen.getAllByRole('dialog').length).toBeGreaterThan(0)
  })

  it('collapses who can use it and the history by default', async () => {
    mount()
    const [finance] = await rows()
    await userEvent.click(within(finance!).getByText('12 people'))
    const panel = await screen.findByRole('dialog')
    for (const [title, hint] of [
      ['Who can use it now', 'Only Dana'],
      ['History', '0 events'],
    ] as const) {
      const row = await within(panel).findByRole('button', { name: new RegExp(`^${title}`) })
      expect(row).toHaveAttribute('aria-expanded', 'false')
      expect(row).toHaveTextContent(hint)
    }
    await userEvent.click(within(panel).getByRole('button', { name: /^History/ }))
    expect(await within(panel).findByText(/Nothing yet/)).toBeInTheDocument()
  })

  it('says nothing is attached when the preview is empty', async () => {
    preview = () => json(previewFor({ items: [], flags: [], area_counts: {} }))
    mount()
    const [finance] = await rows()
    await userEvent.click(within(finance!).getByText('12 people'))
    const panel = await screen.findByRole('dialog')
    expect(await within(panel).findByText('Nothing attached yet')).toBeInTheDocument()
    expect(
      within(panel).getByText(
        'Finance would get a chat with no data, skills or connections. Worth asking Dana to finish it.',
      ),
    ).toBeInTheDocument()
    expect(within(panel).queryByText('What they’d get')).toBeNull()
  })

  it('falls back to the name lists when the preview fails', async () => {
    preview = () => json({ detail: 'down' }, 500)
    mount()
    const [finance] = await rows()
    await userEvent.click(within(finance!).getByText('12 people'))
    const panel = await screen.findByRole('dialog')
    expect(await within(panel).findByText('Knowledge: Ledger, Close checklist')).toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Approve…' })).toBeEnabled()
  })

  it('cautions about a deactivated owner and blocks approving', async () => {
    mount()
    const list = await rows()
    await userEvent.click(within(list[3]!).getByText('1 person'))
    const panel = await screen.findByRole('dialog')
    // One blocking row, said once.
    expect(within(panel).getByText('Max Weber is deactivated')).toBeInTheDocument()
    expect(
      within(panel).getByText(/The agent can’t answer anyone until someone takes it over/),
    ).toBeInTheDocument()
    expect(within(panel).queryByText(/Owner deactivated/)).toBeNull()
    expect(within(panel).getByRole('button', { name: 'Approve…' })).toBeDisabled()
    expect(within(panel).queryByText(/gets a notification/)).toBeNull()
  })

  it('shows a stale request’s reason without a retry hint and refreshes (409)', async () => {
    mount()
    const [finance] = await rows()
    await userEvent.click(within(finance!).getByText('12 people'))
    const panel = await screen.findByRole('dialog')
    failWith = 409
    failDetail = 'The agent was deleted'
    await approveFrom(panel, 'Approve…')
    await waitFor(() => expect(toasts).toContain('The agent was deleted.'))
    expect(toasts.some((t) => t.includes('try again'))).toBe(false)
  })

  it('shows the most recent past decline with its reason', async () => {
    const declined = (group: string, at: string, note: string) => ({
      kind: 'declined',
      group,
      is_everyone: false,
      at,
      note,
      via: 'admin',
      pending: false,
    })
    historyEvents = [
      declined('People Ops', '2026-10-01T10:00:00Z', 'Too broad'),
      declined('Legal', '2026-09-20T10:00:00Z', 'Not yet'),
    ]
    mount()
    const [finance] = await rows()
    await userEvent.click(within(finance!).getByText('12 people'))
    const panel = await screen.findByRole('dialog')
    expect(
      await within(panel).findByText(/Declined for People Ops on .*“Too broad” and 1 more/),
    ).toBeInTheDocument()
  })

  it('lists what only the owner can use and the other access it carries', async () => {
    preview = () =>
      json(previewFor({ other_access: ['semantic models'], owner_only_connections: ['Mailbox'] }))
    mount()
    const [finance] = await rows()
    await userEvent.click(within(finance!).getByText('12 people'))
    const panel = await screen.findByRole('dialog')
    expect(await within(panel).findByText('Also uses Dana’s access to')).toBeInTheDocument()
    expect(within(panel).getByText('semantic models')).toBeInTheDocument()
    expect(within(panel).getByText(/Mailbox can only be used by Dana/)).toBeInTheDocument()
  })

  it('summarises who and what in the approve dialog', async () => {
    mount()
    const [finance] = await rows()
    await userEvent.click(within(finance!).getByText('12 people'))
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('What they’d get')
    await userEvent.click(within(panel).getByRole('button', { name: 'Approve…' }))
    const confirm = await findConfirm()
    expect(within(confirm).getByText('Approve for Finance?')).toBeInTheDocument()
    expect(
      within(confirm).getByText(
        '12 people in Finance will get “Monthly close checker” with Dana’s access.',
      ),
    ).toBeInTheDocument()
    expect(within(confirm).getByText('Tracker runs with Dana’s own login.')).toBeInTheDocument()
    expect(within(confirm).getByText('Tracker can change data.')).toBeInTheDocument()
    expect(
      within(confirm).getByText('Opens Finance data, which Finance doesn’t have yet.'),
    ).toBeInTheDocument()
    await userEvent.click(within(confirm).getByRole('button', { name: 'Cancel' }))
    expect(decided).toHaveLength(0)
  })
})

const openFinance = async () => {
  const [finance] = await rows()
  await userEvent.click(within(finance!).getByText('12 people'))
  return screen.findByRole('dialog')
}

const row = (n: number, extra: Record<string, unknown> = {}) =>
  item({ id: `x${n}`, name: `Item ${String(n).padStart(2, '0')}`, href: null, ...extra })

describe('ShareRequestDecisions panel under load', () => {
  it('Escape closes only the Approve dialog, not the panel under it', async () => {
    mount()
    const panel = await openFinance()
    await userEvent.click(within(panel).getByRole('button', { name: 'Approve…' }))
    const confirm = await findConfirm()
    expect(within(confirm).getByText('Approve')).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByText('Approve for everyone?')).toBeNull())
    expect(screen.getByText('Let Finance use Monthly close checker?')).toBeInTheDocument()
    // With no dialog open, Escape closes the panel as before.
    await userEvent.keyboard('{Escape}')
    await waitFor(() =>
      expect(screen.queryByText('Let Finance use Monthly close checker?')).toBeNull(),
    )
  })

  it('counts a cut list by its full total and says what the tail holds', async () => {
    const shown = Array.from({ length: 50 }, (_, i) => row(i))
    preview = () =>
      json(
        previewFor({
          items: shown,
          everything_areas: ['data'],
          truncated: { data: 12 },
          area_counts: { data: { total: 62, new: 59, has: 3, unknown: 0 } },
          flags: ['all_data'],
        }),
      )
    mount()
    const panel = await openFinance()
    const area = await within(panel).findByTestId('area-data')
    expect(area).toHaveTextContent('Data · 62')
    expect(area).toHaveTextContent('59 new')
    expect(area).toHaveTextContent('3 have it')
    expect(area).toHaveTextContent('12 more · 9 new · 3 they have')
    expect(within(panel).getByTestId('review-new')).toHaveTextContent(
      '59 of 62 are new for Finance',
    )
  })

  it('folds a big area behind “Show N more” and opens it on click', async () => {
    const rowsIn = [
      ...Array.from({ length: 2 }, (_, i) => row(i)),
      ...Array.from({ length: 6 }, (_, i) => row(10 + i, { group_has: true })),
    ]
    preview = () =>
      json(
        previewFor({
          items: rowsIn,
          area_counts: { data: { total: 8, new: 2, has: 6, unknown: 0 } },
          flags: [],
        }),
      )
    mount()
    const panel = await openFinance()
    const area = await within(panel).findByTestId('area-data')
    const header = within(area).getByRole('button', { name: /Data · 8/ })
    expect(header).toHaveAttribute('aria-expanded', 'true')
    expect(within(area).getAllByTestId('share-item')).toHaveLength(2)
    await userEvent.click(within(area).getByRole('button', { name: 'Show 6 they already have' }))
    expect(within(area).getAllByTestId('share-item')).toHaveLength(8)
    await userEvent.click(header)
    expect(header).toHaveAttribute('aria-expanded', 'false')
    expect(within(area).queryAllByTestId('share-item')).toHaveLength(0)
  })

  it('folds an area with nothing new or risky, and says so in its header', async () => {
    const held = Array.from({ length: 7 }, (_, i) => row(i, { group_has: true }))
    preview = () =>
      json(
        previewFor({
          items: held,
          area_counts: { data: { total: 7, new: 0, has: 7, unknown: 0 } },
          flags: [],
        }),
      )
    mount()
    const panel = await openFinance()
    const area = await within(panel).findByTestId('area-data')
    expect(within(area).getByRole('button', { name: /Data · 7/ })).toHaveAttribute(
      'aria-expanded',
      'false',
    )
    expect(area).toHaveTextContent('all 7 they already have')
    // Nothing new and nothing risky: the green all-clear, not a ratio.
    expect(within(panel).getByTestId('review-ok')).toHaveTextContent('Nothing new for Finance')
    expect(within(panel).getByTestId('review-ok')).toHaveTextContent(
      'They already have all 7 items.',
    )
  })

  it('shows the table names in a tooltip over a package’s count', async () => {
    mount()
    const panel = await openFinance()
    await userEvent.hover(await within(panel).findByText('3 tables'))
    const tip = await screen.findAllByText('fx_rates')
    expect(tip.length).toBeGreaterThan(0)
  })

  it('leaves out an “other agents” note when it is the only one', async () => {
    preview = () => json(previewFor({ other_access: ['other agents'] }))
    mount()
    const panel = await openFinance()
    await within(panel).findByTestId('area-data')
    expect(within(panel).queryByText(/Also uses/)).toBeNull()
  })

  it('explains a disabled Approve with a tooltip', async () => {
    mount()
    const list = await rows()
    await userEvent.click(within(list[3]!).getByText('1 person'))
    const panel = await screen.findByRole('dialog')
    const approve = within(panel).getByRole('button', { name: 'Approve…' })
    expect(approve).toBeDisabled()
    await userEvent.hover(approve.parentElement!)
    expect(
      (await screen.findAllByText('The owner is deactivated, so the agent can’t answer anyone.'))
        .length,
    ).toBeGreaterThan(0)
  })
})

describe('ShareRequestDecisions audience', () => {
  const person = (id: string, name: string, extra: Record<string, unknown> = {}) => ({
    user_id: id,
    email: `${id}@example.com`,
    name,
    active: true,
    source: 'admin',
    ...extra,
  })

  it('is closed until opened, then lists a small group with the owner tagged', async () => {
    members = [
      person('u-a1', 'Dana Novak'),
      person('z', 'Zoe Zed'),
      person('b', 'Bram Kuiper'),
      person('d', 'Dawit Seyoum', { active: false }),
    ]
    mount()
    const panel = await openFinance()
    const strip = within(panel).getByRole('button', { name: /Finance/ })
    expect(strip).toHaveAttribute('aria-expanded', 'false')
    expect(within(panel).queryByText('Bram Kuiper')).toBeNull()
    await userEvent.click(strip)
    expect(strip).toHaveAttribute('aria-expanded', 'true')
    await within(panel).findByText('Bram Kuiper')
    const names = Array.from(
      panel.querySelectorAll('.rv-mem__who'),
      (n) => n.firstChild?.textContent,
    )
    expect(names).toEqual(['Bram Kuiper', 'Zoe Zed', 'Dana Novak', 'Dawit Seyoum'])
    const tags = Array.from(panel.querySelectorAll('.rv-mem__tag'), (n) => n.textContent)
    expect(tags).toEqual(['Owner', 'Deactivated'])
    expect(within(panel).queryByRole('textbox', { name: /Search/ })).toBeNull()
  })

  it('gives a big group search, a peek, “Show all” and a link to Access', async () => {
    members = Array.from({ length: 14 }, (_, i) =>
      person(`m${i}`, `Person ${String.fromCharCode(65 + i)}`),
    )
    mount()
    const panel = await openFinance()
    await userEvent.click(within(panel).getByRole('button', { name: /Finance/ }))
    await within(panel).findByText('Person A')
    expect(within(panel).getByText('Person E')).toBeInTheDocument()
    expect(within(panel).queryByText('Person F')).toBeNull()
    expect(within(panel).getByRole('link', { name: 'Open group in Access ›' })).toHaveAttribute(
      'href',
      '/admin/access?group=g-r1',
    )
    await userEvent.type(
      within(panel).getByRole('textbox', { name: 'Search 14 people' }),
      'person n',
    )
    expect(within(panel).getByText('Person N')).toBeInTheDocument()
    expect(within(panel).queryByText('Person A')).toBeNull()
    await userEvent.clear(within(panel).getByRole('textbox', { name: 'Search 14 people' }))
    await userEvent.click(within(panel).getByRole('button', { name: 'Show all 14' }))
    expect(within(panel).getByText('Person N')).toBeInTheDocument()
  })

  it('says when the people could not be loaded', async () => {
    members = 500
    mount()
    const panel = await openFinance()
    await userEvent.click(within(panel).getByRole('button', { name: /Finance/ }))
    expect(await within(panel).findByText(/The people couldn’t be loaded/)).toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })
})

describe('ShareRequestDecisions list signals', () => {
  it('flags risk and what is new, like the review', async () => {
    inventory.rows[0]!.pending_shares = [
      request('r1', 'Finance', ago(75 * H), {
        new_count: 4,
        total_count: 6,
        can_change_data: true,
        acts_as_owner: true,
      }),
      request('r2', 'Sales', ago(5 * H), { new_count: 0, total_count: 7 }),
    ]
    mount()
    const [finance, , sales] = (await rows()) as HTMLElement[]
    expect(within(finance!).getByText('Changes data')).toBeInTheDocument()
    expect(within(finance!).getByText('As Dana')).toBeInTheDocument()
    expect(within(finance!).getByText('4 new of 6')).toBeInTheDocument()
    expect(within(sales!).getByText('Nothing new')).toBeInTheDocument()
  })
})
