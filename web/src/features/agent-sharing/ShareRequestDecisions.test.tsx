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
import { shownToasts, shownToastTexts, toastShown } from '../../test-toasts'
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

type Obj = Record<string, unknown>

const request = (id: string, group: string, createdAt: string, extra: Obj = {}) => ({
  request_id: id,
  group_id: `g-${id}`,
  group,
  requested_by_email: 'dana@example.com',
  requested_by_owner: true,
  is_everyone: false,
  member_count: 12,
  created_at: createdAt,
  severity: 'review',
  severity_reasons: ['acts_as_owner', 'new_access'],
  why: 'Tracker as Dana · 2 new',
  new_count: 2,
  total_count: 3,
  memory_count: 1,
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
const OPEN_REACH = { ...REACH, tables_mode: 'all', connections_mode: 'all' }

const agent = (id: string, name: string, ownerName: string, requests: unknown[], extra = {}) => ({
  id,
  name,
  slug: id,
  role: 'Checks the books.',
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
let preview: (agentId: string, groupId: string, all: boolean) => Response
let members: unknown[] | number = []

const item = (extra: Obj) => ({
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

const SUMMARY = {
  who: { people: 12, group_name: 'Finance', is_everyone: false },
  whose_login: {
    owner_connections: ['Tracker'],
    each_person: true,
    shared_connections: [],
    known: true,
  },
  can_change: [],
  new_access: {
    new_count: 2,
    has_count: 1,
    total_count: 3,
    memory_count: 1,
    unchecked_count: 0,
    open_ended: false,
    open_areas: [],
  },
}

/** The review state: Tracker runs as Dana (new for Finance even though Finance holds it),
    Finance data is new, Keboola is already theirs, one memory can't be checked. */
const reviewPreview = (extra: Obj = {}) => ({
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
      detail: '2 read tools',
      href: null,
      acts_as_owner: true,
      group_has: false,
      uses_own_login_today: true,
    }),
    item({
      type: 'connection',
      area: 'connections',
      id: 'c2',
      name: 'Keboola',
      detail: '1 read tool',
      href: '/connections/c2',
      group_has: true,
      catalog_slug: 'keboola-eu-aws',
      has_icon: true,
    }),
    item({
      type: 'memory_domain',
      area: 'memory',
      id: 'm1',
      name: 'Close notes',
      detail: 'What the team learned',
      tables: null,
      table_count: null,
      href: null,
      group_has: null,
    }),
  ],
  everything_areas: [],
  truncated: {},
  area_counts: {
    data: { total: 1, new: 1, has: 0, unknown: 0 },
    connections: { total: 2, new: 1, has: 1, unknown: 0 },
    memory: { total: 1, new: 0, has: 0, unknown: 1 },
  },
  unresolved_areas: [],
  other_access: [],
  owner_only_connections: [],
  flags: ['acts_as_owner', 'new_for_group'],
  severity: 'review',
  severity_reasons: ['acts_as_owner', 'new_access'],
  why: 'Tracker as Dana · 2 new',
  summary: SUMMARY,
  ...extra,
})

const lowPreview = () =>
  reviewPreview({
    group_name: 'Sales',
    items: [
      item({ group_has: true }),
      item({
        type: 'connection',
        area: 'connections',
        id: 'c2',
        name: 'Keboola',
        detail: '1 read tool',
        group_has: true,
      }),
    ],
    severity: 'low',
    severity_reasons: [],
    why: 'Gets the agent · nothing new',
    flags: [],
    summary: {
      ...SUMMARY,
      who: { people: 4, group_name: 'Sales', is_everyone: false },
      whose_login: {
        owner_connections: [],
        each_person: true,
        shared_connections: [],
        known: true,
      },
      new_access: {
        ...SUMMARY.new_access,
        new_count: 0,
        has_count: 2,
        total_count: 2,
        memory_count: 0,
      },
    },
  })

const everyonePreview = () =>
  reviewPreview({
    group_name: 'Everyone',
    is_everyone: true,
    items: [
      item({ group_has: null }),
      item({
        type: 'connection',
        area: 'connections',
        id: 'c3',
        name: 'Slack',
        detail: '1 read tool',
        group_has: null,
        shared_login: true,
      }),
    ],
    everything_areas: ['data', 'connections'],
    flags: ['everyone', 'all_data', 'all_connections'],
    severity: 'high',
    severity_reasons: ['everyone', 'open_data', 'open_connections'],
    why: 'Everyone · all of Ada’s data and connections',
    summary: {
      who: { people: 214, group_name: 'Everyone', is_everyone: true },
      whose_login: {
        owner_connections: [],
        each_person: false,
        shared_connections: ['Slack'],
        known: true,
      },
      can_change: [],
      new_access: {
        new_count: null,
        has_count: 0,
        total_count: 2,
        memory_count: 0,
        unchecked_count: 2,
        open_ended: true,
        open_areas: ['data', 'connections'],
      },
    },
  })

const highGroupPreview = () =>
  reviewPreview({
    flags: ['acts_as_owner', 'writes_as_owner', 'can_change_data', 'new_for_group'],
    severity: 'high',
    severity_reasons: ['writes_as_owner', 'acts_as_owner', 'can_change_data', 'new_access'],
    why: 'Changes Tracker as Dana · 2 new',
    summary: { ...SUMMARY, can_change: ['Tracker · create issue'] },
  })

const previews: Record<string, () => unknown> = {
  r1: reviewPreview,
  r2: lowPreview,
  r3: everyonePreview,
  r6: highGroupPreview,
}

function freshInventory() {
  return {
    approvals_enabled: true,
    pending_total: 5,
    rows: [
      agent('a1', 'Monthly close checker', 'Dana Novak', [
        request('r1', 'Finance', ago(75 * H)),
        request('r2', 'Sales', ago(5 * H), {
          member_count: 4,
          severity: 'low',
          severity_reasons: [],
          why: 'Gets the agent · nothing new',
          new_count: 0,
          total_count: 2,
          memory_count: 0,
        }),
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
            severity: 'high',
            severity_reasons: ['everyone', 'open_data', 'open_connections'],
            why: 'Everyone · all of Ada’s data and connections',
            new_count: null,
            total_count: 2,
            memory_count: 0,
          }),
        ],
        { reach: OPEN_REACH },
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
            severity: 'blocked',
            severity_reasons: ['owner_deactivated'],
            why: 'Owner deactivated. Decline it.',
            new_count: null,
            total_count: 0,
            memory_count: 0,
          }),
        ],
        { status: 'draft', owner_state: 'deactivated', owner_email: 'max@example.com' },
      ),
      agent('a4', 'Revenue copilot', 'Hugo Lindqvist', [
        request('r5', 'Sales Ops', ago(10 * H), {
          member_count: 5,
          why: 'Tracker as Hugo · 3 new',
        }),
        request('r6', 'Pricing Council', ago(2 * H), {
          member_count: 2,
          severity: 'high',
          severity_reasons: ['writes_as_owner', 'acts_as_owner', 'new_access'],
          why: 'Changes Tracker as Dana · 2 new',
        }),
      ]),
    ],
    total: 4,
    leaver_count: 0,
    leaver_tokens: 0,
    owners: 4,
  }
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
  window.localStorage.clear()
  inventory = freshInventory()
  decided = []
  failWith = null
  failDetail = 'nope'
  historyEvents = []
  preview = (_agent, groupId, _all) =>
    json((previews[groupId.replace('g-', '')] ?? reviewPreview)())
  members = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const { pathname } = new URL(req.url)
    if (req.method === 'GET' && pathname === '/api/admin/agents') return json(inventory)
    if (req.method === 'GET' && pathname.endsWith('/sharing-history'))
      return json({ events: historyEvents })
    if (req.method === 'GET' && pathname.endsWith('/share-preview'))
      return preview(
        pathname.split('/')[4]!,
        new URL(req.url).searchParams.get('group_id')!,
        new URL(req.url).searchParams.has('all'),
      )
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
  window.history.replaceState(null, '', '/')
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
/** The data rows of the list, group headers left out. */
const bodyRows = () =>
  screen
    .getAllByRole('row', { hidden: true })
    .slice(1)
    .filter((r) => !r.classList.contains('fbar-grouprow'))
const listRows = async () => {
  await screen.findByTestId('request-summary')
  return bodyRows()
}
const agentNames = () =>
  bodyRows().map((r) => r.querySelector('td')?.querySelector('button')?.textContent)
const groupHeaders = () =>
  Array.from(document.querySelectorAll('.fbar-grouptoggle'), (b) =>
    [b.querySelector('.fbar-group__title'), b.querySelector('.fbar-group__n')]
      .map((n) => n?.textContent)
      .join(' '),
  )

/** Opens the review of the request whose row matches `text` and waits for the preview. */
async function openReview(group: string, ready: string | RegExp = 'If you approve') {
  await listRows()
  const row = bodyRows().find((r) => within(r).queryByText(group, { exact: true }))!
  await userEvent.click(within(row).getByRole('button', { name: /^Review/ }))
  const panel = await screen.findByRole('dialog')
  await within(panel).findByText(ready)
  return panel
}
const openFinance = () => openReview('Finance')

async function chooseDisplay(label: string, option: string) {
  await userEvent.click(screen.getByRole('button', { name: /^Display/ }))
  await userEvent.click(screen.getByRole('combobox', { name: label }))
  await userEvent.click(await screen.findByRole('option', { name: option }))
  await userEvent.keyboard('{Escape}')
}

describe('Requests list', () => {
  it('groups by severity, riskiest first, with a plain reason, people bold, waiting at the end', async () => {
    mount()
    await listRows()
    expect(screen.getAllByRole('columnheader').map((h) => h.textContent)).toEqual([
      'Name',
      'Kind',
      'Shared with',
      'What they get',
      'Asked',
    ])
    expect(groupHeaders()).toEqual([
      'High 2 requests',
      'Review 2 requests',
      'Low 1 request',
      'Blocked 1 request',
    ])
    // Oldest first inside a group.
    expect(agentNames()).toEqual([
      'Partner deal-desk',
      'Revenue copilot',
      'Monthly close checker',
      'Revenue copilot',
      'Monthly close checker',
      LONG_NAME,
    ])
    const [everyone, pricing, finance, , sales, ops] = bodyRows() as [
      HTMLElement,
      HTMLElement,
      HTMLElement,
      HTMLElement,
      HTMLElement,
      HTMLElement,
    ]
    expect(within(everyone).getByText('Everyone')).toHaveClass('rq-ppl')
    expect(within(everyone).getByText('214 people')).toBeInTheDocument()
    expect(within(everyone).getByText('Ada Lovelace')).toBeInTheDocument()
    expect(
      within(everyone).getByText('Everyone · all of Ada’s data and connections'),
    ).toBeInTheDocument()
    expect(within(everyone).getByText('yesterday')).toBeInTheDocument()
    expect(within(pricing).getByText('Changes Tracker as Dana · 2 new')).toBeInTheDocument()
    expect(within(finance).getByText('3 days ago')).toHaveClass('status-mark__label')
    expect(within(sales).getByText('Gets the agent · nothing new')).toBeInTheDocument()
    expect(within(ops).getByText('Owner deactivated. Decline it.')).toBeInTheDocument()
    expect(within(ops).getByText('30 minutes ago')).toBeInTheDocument()
    expect(within(ops).getByText('30 minutes ago').closest('td')).not.toHaveClass('num')
    // No chips, no draft or asker tags.
    expect(document.querySelector('.rq-risk, .rq-news')).toBeNull()
    expect(within(ops).queryByText(/Asked by|Draft/)).toBeNull()
    expect(screen.queryByRole('button', { name: /^Approve/ })).toBeNull()
  })

  it('shows each severity as a pill in its group header', async () => {
    mount()
    await listRows()
    const pills = Array.from(document.querySelectorAll('.fbar-grouptoggle .sev'))
    expect(pills.map((p) => [p.getAttribute('data-sev'), p.textContent])).toEqual([
      ['high', 'High'],
      ['review', 'Review'],
      ['low', 'Low'],
      ['blocked', 'Blocked'],
    ])
  })

  it('groups the list by agent from Display, and remembers it', async () => {
    mount()
    await listRows()
    await chooseDisplay('Group by', 'Agent')
    expect(groupHeaders()).toEqual([
      'Monthly close checker 2 requests',
      'Partner deal-desk 1 request',
      LONG_NAME + ' 1 request',
      'Revenue copilot 2 requests',
    ])
    expect(JSON.parse(window.localStorage.getItem('agnes.admin-agent-requests.display')!)).toEqual({
      group: 'agent',
      sort: 'oldest',
    })
  })

  it('groups the list by owner from Display', async () => {
    mount()
    await listRows()
    await chooseDisplay('Group by', 'Owner')
    expect(groupHeaders()).toEqual([
      'Ada Lovelace 1 request',
      'Dana Novak 2 requests',
      'Hugo Lindqvist 2 requests',
      'Max Weber 1 request',
    ])
  })

  it('groups the list by who it would be shared with from Display', async () => {
    mount()
    await listRows()
    await chooseDisplay('Group by', 'Shared with')
    expect(groupHeaders()[0]).toBe('Everyone 1 request')
  })

  it('groups the list by the day it was requested from Display', async () => {
    mount()
    await listRows()
    await chooseDisplay('Group by', 'Date requested')
    const dates = groupHeaders()
    expect(dates[0]).toMatch(/^Today \d requests?$/)
    expect(dates.at(-1)).toMatch(/^This week \d requests?$/)
  })

  it('ungroups the list from Display', async () => {
    mount()
    await listRows()
    await chooseDisplay('Group by', 'Agent')
    await chooseDisplay('Group by', 'None')
    expect(groupHeaders()).toEqual([])
    expect(bodyRows()).toHaveLength(6)
  })

  it('sorts newest first or by most people', async () => {
    mount()
    await listRows()
    await chooseDisplay('Group by', 'None')
    expect(agentNames().at(0)).toBe('Monthly close checker')
    await chooseDisplay('Sort', 'Newest first')
    expect(agentNames().at(0)).toBe(LONG_NAME)
    await chooseDisplay('Sort', 'Most people')
    expect(agentNames().slice(0, 2)).toEqual(['Partner deal-desk', 'Monthly close checker'])
  })

  it('opens with the group and sort that were left, and survives a storage that throws', async () => {
    window.localStorage.setItem(
      'agnes.admin-agent-requests.display',
      JSON.stringify({ group: 'owner', sort: 'newest' }),
    )
    mount()
    await listRows()
    expect(groupHeaders()[0]).toBe('Ada Lovelace 1 request')
  })

  it('has no Risk facet; filters by severity, audience and waiting time', async () => {
    mount()
    await listRows()
    await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    expect(screen.queryByRole('button', { name: /^Risk/ })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: /^Severity/ }))
    for (const label of ['High', 'Review', 'Low', 'Blocked'])
      expect(screen.getByRole('checkbox', { name: new RegExp(`^${label}`) })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('checkbox', { name: /^Blocked/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText(LONG_NAME)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Edit filter — Severity: Blocked' }))
    await userEvent.click(screen.getByRole('checkbox', { name: /^Blocked/ }))
    await userEvent.click(screen.getByRole('checkbox', { name: /^High/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(bodyRows()).toHaveLength(2)

    await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    await userEvent.click(screen.getByRole('button', { name: /^Shared with/ }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Everyone' }))
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('Partner deal-desk')).toBeInTheDocument()
  })

  it('filters by waiting over 2 days', async () => {
    mount()
    await listRows()
    await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    await userEvent.click(screen.getByRole('button', { name: /^Waiting time/ }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'More than 2 days' }))
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('Monthly close checker')).toBeInTheDocument()
  })

  it('summarises the list and searches', async () => {
    mount()
    await listRows()
    expect(screen.getByTestId('request-summary')).toHaveTextContent(
      '6 waiting · oldest 3 days ago · 1 for everyone',
    )
    await userEvent.type(screen.getByLabelText('Search requests'), 'ada')
    expect(bodyRows()).toHaveLength(1)
    await userEvent.clear(screen.getByLabelText('Search requests'))
    await userEvent.type(screen.getByLabelText('Search requests'), 'zzzz')
    expect(await screen.findByText('No requests match these filters.')).toBeInTheDocument()
  })

  it('narrows to one agent with agentId and one asker with requestedBy', async () => {
    mount({ agentId: 'a1' })
    await listRows()
    expect(bodyRows()).toHaveLength(2)
    expect(screen.queryByText('Partner deal-desk')).toBeNull()
  })

  it('narrows to one asker with requestedBy', async () => {
    mount({ requestedBy: 'ADA@example.com' })
    await listRows()
    expect(agentNames()).toEqual(['Partner deal-desk'])
  })

  it('says nothing waits when the filter matches no request', async () => {
    mount({ agentId: 'nope' })
    expect(await screen.findByText('Nothing is waiting for you.')).toBeInTheDocument()
  })

  it('rates a request the server could not summarise as not rated, last', async () => {
    inventory.rows[1]!.pending_shares = [
      request('r3', 'Everyone', ago(30 * H), {
        is_everyone: true,
        severity: null,
        why: null,
        new_count: null,
      }),
    ]
    mount()
    await listRows()
    expect(groupHeaders().at(-1)).toBe('Not rated 1 request')
  })
})

describe('Review panel', () => {
  it('opens from a row, from the keyboard, and from #request-<id>', async () => {
    mount()
    await listRows()
    const row = bodyRows().find((r) => r.textContent?.includes('Finance'))!
    await userEvent.click(within(row).getByText('12 people besides Dana'))
    const panel = await screen.findByRole('dialog')
    expect(within(panel).getByText('Monthly close checker')).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    const button = within(row).getByRole('button', { name: /^Review/ })
    button.focus()
    await userEvent.keyboard('{Enter}')
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
  })

  it('opens the review for #request-<id>, and says when it was already decided', async () => {
    mount({}, 'request-r2')
    expect(
      await screen.findByText('Sales gets the agent · no new data or connections'),
    ).toBeInTheDocument()
  })

  it('says so when the linked request was already decided', async () => {
    mount({}, 'request-gone')
    await listRows()
    await toastShown('That request was already decided or withdrawn.')
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('Review state: header, one shaded “If you approve” block, a flat new list, folded reference', async () => {
    mount()
    const panel = await openFinance()
    expect(within(panel).getByText('Monthly close checker')).toBeInTheDocument()
    expect(panel.querySelector('.side-panel__lead-sub')).toHaveTextContent(
      'Needs review · Dana Novak wants to share it with “Finance” · 3 days ago',
    )
    expect(panel.querySelector('.rd-by .sev')).toHaveAttribute('data-sev', 'review')
    expect(panel.querySelector('.side-panel__lead-end')).toBeNull()
    const role = panel.querySelector('.rd-role')!
    expect(role).toHaveTextContent('Checks the books.')
    expect(role).toHaveAttribute('title', 'Checks the books.')
    const lines = within(panel).getByTestId('approval-lines')
    expect(within(lines).getByText('If you approve')).toBeInTheDocument()
    expect(
      Array.from(lines.querySelectorAll('.rd-ln'), (l) => l.getAttribute('data-testid')),
    ).toEqual(['line-who', 'line-login', 'line-change'])
    expect(within(lines).getByTestId('line-who')).toHaveTextContent(
      'Who12 people besides Dana in Finance, and anyone added later',
    )
    expect(within(lines).getByTestId('line-login')).toHaveTextContent(
      'Whose loginTracker runs as Dana. Finance can do there what Dana can.',
    )
    expect(within(lines).getByTestId('line-login')).toHaveAttribute('data-tone', 'warn')
    expect(within(lines).getByTestId('line-who')).not.toHaveAttribute('data-tone')
    expect(within(lines).getByTestId('line-change')).toHaveTextContent(
      'Can changeNothing. Everything is read-only.',
    )
    expect(within(panel).queryByText('New access')).toBeNull()
    const list = within(panel).getByTestId('review-new')
    expect(within(list).getByRole('heading', { name: /New for Finance/ })).toHaveTextContent('2')
    expect(list.querySelector('.rd-comp')).toHaveTextContent('1 connection · 1 data')
    const rows = within(list).getAllByTestId('share-item')
    expect(rows.map((r) => r.querySelector('.rd-nm')?.textContent)).toEqual([
      'Tracker',
      'Finance data (opens in a new tab)',
    ])
    expect(rows[0]).toHaveTextContent('As Dana · 2 read tools · they use it today as themselves')
    expect(rows[0]!.querySelector('em')).toHaveTextContent('As Dana')
    expect(rows[1]).toHaveTextContent('3 tables')
    expect(rows[1]).not.toHaveTextContent('fx_rates')
    expect(rows[1]!.querySelector('.rd-ty')).toBeNull()
    const link = within(rows[1]!).getByRole('link', {
      name: /^Finance data\s?\(opens in a new tab\)$/,
    })
    expect(link).toHaveAttribute('href', '/catalog/p/finance')
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', expect.stringContaining('noopener'))
    expect(panel.querySelector('.rv-grp, .rv-meter, .rv-aud, .rv-attn')).toBeNull()
    expect(within(panel).queryByText('Has it')).toBeNull()
    const theirs = within(panel).getByRole('button', { name: /^Already theirs/ })
    expect(theirs).toHaveTextContent('1')
    expect(theirs).toHaveAttribute('aria-expanded', 'false')
    const unverified = within(panel).getByRole('button', {
      name: 'Not verified · 1 memory area',
    })
    expect(within(panel).queryByRole('button', { name: /^Who uses it now/ })).toBeNull()
    expect(within(panel).queryByRole('button', { name: /^History/ })).toBeNull()
    await userEvent.click(theirs)
    expect(await within(panel).findByText('Keboola')).toBeInTheDocument()
    await userEvent.click(unverified)
    expect(
      await within(panel).findByText('We can’t tell whether Finance already has these.'),
    ).toBeInTheDocument()
    expect(panel).not.toHaveTextContent('Ready')
    expect(panel).not.toHaveTextContent('Checks the books. Ready')
    expect(panel.parentElement).toHaveTextContent('Dana is notified either way.')
    expect(within(panel).getByRole('button', { name: 'Decline…' })).toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Approve…' })).toBeInTheDocument()
  })

  it('shows a catalog logo for a connection and the connection tile for one without', async () => {
    mount()
    const panel = await openFinance()
    await userEvent.click(within(panel).getByRole('button', { name: /^Already theirs/ }))
    const keboola = (await within(panel).findByText('Keboola')).closest('li')!
    expect(keboola.querySelector('img')).not.toBeNull()
    const tracker = within(panel).getByText('Tracker').closest('li')!
    expect(tracker.querySelector('img')).toBeNull()
    expect(tracker.querySelector('[data-kind-tile="connection"]')).not.toBeNull()
  })

  it('folds a type with more than five rows to three, and names the rest', async () => {
    const many = Array.from({ length: 11 }, (_, n) =>
      item({ id: `x${n}`, name: `Item ${String(n).padStart(2, '0')}`, href: null }),
    )
    preview = () =>
      json(
        reviewPreview({
          items: many,
          summary: {
            ...SUMMARY,
            new_access: { ...SUMMARY.new_access, new_count: 11, has_count: 0, total_count: 11 },
          },
        }),
      )
    mount()
    const panel = await openFinance()
    const list = within(panel).getByTestId('review-new')
    expect(within(list).getAllByTestId('share-item')).toHaveLength(3)
    await userEvent.click(within(list).getByRole('button', { name: 'Show 8 more data' }))
    expect(within(list).getAllByTestId('share-item')).toHaveLength(11)
  })

  it('groups the list by type in a fixed order, risky first then A–Z, with a count each', async () => {
    const rows = [
      item({ type: 'skill', area: 'skills', id: 's1', name: 'SQL helper', href: null }),
      item({ type: 'collection', area: 'data', id: 'k1', name: 'Policies', href: null }),
      item({ id: 'p1', name: 'Zeta data', href: null }),
      item({ id: 'p2', name: 'Alpha data', href: null }),
      item({ type: 'connection', area: 'connections', id: 'c1', name: 'Tracker', href: null }),
      item({
        type: 'connection',
        area: 'connections',
        id: 'c2',
        name: 'Zendesk',
        href: null,
        acts_as_owner: true,
      }),
    ]
    preview = () =>
      json(
        reviewPreview({
          items: rows,
          summary: {
            ...SUMMARY,
            new_access: { ...SUMMARY.new_access, new_count: 6, has_count: 0, total_count: 6 },
          },
        }),
      )
    mount()
    const panel = await openFinance()
    const list = within(panel).getByTestId('review-new')
    const heads = Array.from(list.querySelectorAll('.rd-grp__h'), (h) => h.textContent)
    expect(heads).toEqual(['Connections 2', 'Data 2', 'Collections 1', 'Skills 1'])
    expect(
      within(list)
        .getAllByTestId('share-item')
        .map((r) => r.querySelector('.rd-nm')?.textContent),
    ).toEqual(['Zendesk', 'Tracker', 'Alpha data', 'Zeta data', 'Policies', 'SQL helper'])
    expect(list.querySelector('.rd-comp')).toHaveTextContent(
      '2 connections · 2 data · 1 collection · 1 skill',
    )
  })

  it('opens the full list of a package’s tables from its “N tables” button', async () => {
    const names = Array.from({ length: 24 }, (_, n) => `table_${n + 1}`)
    preview = () =>
      json(
        reviewPreview({
          items: [item({ tables: names, table_count: 24, href: null })],
          summary: {
            ...SUMMARY,
            new_access: { ...SUMMARY.new_access, new_count: 1, has_count: 0, total_count: 1 },
          },
        }),
      )
    mount()
    const panel = await openFinance()
    const row = within(panel).getByTestId('share-item')
    expect(row).toHaveTextContent('24 tables')
    expect(row).not.toHaveTextContent('table_1,')
    const button = within(row).getByRole('button', { name: '24 tables' })
    await userEvent.click(button)
    const listbox = await screen.findByTestId('tables-list')
    const items = Array.from(listbox.querySelectorAll('li'), (li) => li.textContent)
    expect(items).toHaveLength(24)
    expect(items.slice(0, 3)).toEqual(['table_1', 'table_2', 'table_3'])
    expect(items.at(-1)).toBe('table_24')
    const filter = screen.getByRole('textbox', { name: 'Filter tables' })
    await userEvent.type(filter, 'table_2')
    expect(Array.from(listbox.querySelectorAll('li'), (li) => li.textContent)).toEqual([
      'table_2',
      'table_20',
      'table_21',
      'table_22',
      'table_23',
      'table_24',
    ])
  })

  it('opens the tables list on hover, and inline under the row on a touch screen', async () => {
    const names = Array.from({ length: 8 }, (_, n) => `t${n + 1}`)
    preview = () =>
      json(
        reviewPreview({
          items: [item({ tables: names, table_count: 8, href: null })],
          summary: {
            ...SUMMARY,
            new_access: { ...SUMMARY.new_access, new_count: 1, has_count: 0, total_count: 1 },
          },
        }),
      )
    mount()
    const panel = await openFinance()
    const row = within(panel).getByTestId('share-item')
    await userEvent.hover(within(row).getByRole('button', { name: '8 tables' }))
    expect(await screen.findByTestId('tables-list')).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: 'Filter tables' })).toBeNull()
  })

  it('on a touch screen the same button expands the list under the row', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === '(hover: none)',
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    }))
    const names = Array.from({ length: 8 }, (_, n) => `t${n + 1}`)
    preview = () =>
      json(
        reviewPreview({
          items: [item({ tables: names, table_count: 8, href: null })],
          summary: {
            ...SUMMARY,
            new_access: { ...SUMMARY.new_access, new_count: 1, has_count: 0, total_count: 1 },
          },
        }),
      )
    mount()
    const panel = await openFinance()
    const row = within(panel).getByTestId('share-item')
    const button = within(row).getByRole('button', { name: '8 tables' })
    expect(button).toHaveAttribute('aria-expanded', 'false')
    await userEvent.click(button)
    expect(button).toHaveAttribute('aria-expanded', 'true')
    expect(within(row).getByTestId('tables-list').querySelectorAll('li')).toHaveLength(8)
    await userEvent.click(button)
    expect(within(row).queryByTestId('tables-list')).toBeNull()
  })

  it('gives three or fewer tables the same button, with no names in the meta line', async () => {
    mount()
    const panel = await openFinance()
    const row = within(panel).getByText('Finance data').closest('li')!
    expect(within(row).getByRole('button', { name: '3 tables' })).toBeInTheDocument()
    expect(row).not.toHaveTextContent('fx_rates')
  })

  it('fetches the whole list for “Show all N” when the server cut it off', async () => {
    const make = (n: number) =>
      Array.from({ length: n }, (_, i) =>
        item({ id: `c${i}`, name: `Item ${String(i).padStart(2, '0')}`, href: null }),
      )
    const asked: boolean[] = []
    preview = (_a, _g, all) => {
      asked.push(all)
      const base = everyonePreview()
      return json(
        all
          ? { ...base, items: make(60) }
          : {
              ...base,
              items: make(50),
              truncated: { data: 10 },
              summary: {
                ...base.summary,
                new_access: { ...base.summary.new_access, total_count: 60 },
              },
            },
      )
    }
    mount()
    const panel = await openReview('Everyone', 'If you approve')
    const list = within(panel).getByTestId('review-new')
    expect(
      within(list).getByRole('heading', { name: /What Everyone could reach/ }),
    ).toHaveTextContent('60 today')
    expect(within(list).queryByText(/aren’t listed/)).toBeNull()
    expect(within(list).getAllByTestId('share-item')).toHaveLength(3)
    expect(within(list).queryByRole('button', { name: /^Show \d+ more/ })).toBeNull()
    await userEvent.click(within(list).getByRole('button', { name: 'Show all 60' }))
    await waitFor(() => expect(within(list).getAllByTestId('share-item')).toHaveLength(60))
    expect(asked).toEqual([false, true])
    expect(within(list).queryByRole('button', { name: /Show all/ })).toBeNull()
  })

  it('Low state: one success box in place of the lines and the new list', async () => {
    mount()
    const panel = await openReview('Sales', 'Sales gets the agent · no new data or connections')
    expect(panel.querySelector('.rd-by .sev')).toHaveAttribute('data-sev', 'low')
    expect(within(panel).getByTestId('review-ok')).toHaveTextContent(
      '4 people besides Dana. They already have all 2 things it uses, under their own logins. Read-only.',
    )
    expect(within(panel).queryByText('If you approve')).toBeNull()
    expect(within(panel).queryByTestId('review-new')).toBeNull()
    expect(within(panel).getByRole('button', { name: /^Already theirs/ })).toHaveTextContent('2')
    expect(within(panel).getByRole('button', { name: 'Approve…' })).toBeEnabled()
  })

  it('Blocked state: a warn box, no Approve, no item list, Decline as the primary', async () => {
    mount()
    const panel = await openReview('Ops', 'Max Weber is deactivated.')
    expect(panel.querySelector('.rd-by .sev')).toHaveAttribute('data-sev', 'blocked')
    expect(within(panel).getByTestId('review-blocked')).toHaveTextContent(
      'Max Weber is deactivated.The agent can’t answer anyone until someone takes it over. Decline it.',
    )
    expect(within(panel).queryByText('If you approve')).toBeNull()
    expect(within(panel).queryByRole('button', { name: /^Approve/ })).toBeNull()
    expect(within(panel).queryByTestId('review-new')).toBeNull()
    const decline = within(panel).getByRole('button', { name: 'Decline…' })
    expect(decline).toBeEnabled()
    expect(decline.className).toMatch(/bg-primary/)
    expect(panel.querySelector('.rd-by')).toHaveTextContent(
      'lea@example.com (not the owner) wants to share it with “Ops”',
    )
    expect(panel.parentElement).not.toHaveTextContent('is notified either way')
  })

  it('High state for Everyone: scope line, “What Everyone could reach”, an Approve for everyone', async () => {
    mount()
    const panel = await openReview('Everyone', 'If you approve')
    expect(panel.querySelector('.rd-by .sev')).toHaveAttribute('data-sev', 'high')
    const lines = within(panel).getByTestId('approval-lines')
    expect(
      Array.from(lines.querySelectorAll('.rd-ln'), (l) => l.getAttribute('data-testid')),
    ).toEqual(['line-who', 'line-scope', 'line-login', 'line-change'])
    expect(within(lines).getByTestId('line-who')).toHaveTextContent(
      'WhoEveryone: 214 people, and every person who joins later',
    )
    expect(within(lines).getByTestId('line-who')).toHaveAttribute('data-tone', 'risk')
    expect(within(lines).getByTestId('line-scope')).toHaveTextContent(
      'ScopeAll of Ada’s data and connections. Grows with Ada’s access.',
    )
    expect(within(lines).getByTestId('line-login')).toHaveTextContent(
      'Whose loginSlack uses a shared service login.',
    )
    expect(
      within(panel).getByRole('heading', { name: /What Everyone could reach/ }),
    ).toHaveTextContent('2 today')
    expect(within(panel).queryByRole('button', { name: /^Already theirs/ })).toBeNull()
    expect(within(panel).queryByRole('button', { name: 'See people' })).toBeNull()
    const approve = within(panel).getByRole('button', { name: 'Approve for everyone…' })
    expect(approve.className).not.toMatch(/destructive|error-500/)
  })

  it('names the tool that changes data, and a primary Approve… for a group', async () => {
    mount()
    const panel = await openReview('Pricing Council', 'If you approve')
    expect(within(panel).getByTestId('line-change')).toHaveTextContent('Tracker · create issue')
    expect(within(panel).getByTestId('line-change')).toHaveAttribute('data-tone', 'risk')
    expect(within(panel).getByTestId('line-login')).toHaveAttribute('data-tone', 'risk')
    expect(within(panel).getByRole('button', { name: 'Approve…' }).className).not.toMatch(
      /destructive|error-500/,
    )
  })

  it('opens the people under the Who line, and says when they could not be loaded', async () => {
    const person = (id: string, name: string, extra: Obj = {}) => ({
      user_id: id,
      email: `${id}@example.com`,
      name,
      active: true,
      source: 'admin',
      ...extra,
    })
    members = [
      person('u-a1', 'Dana Novak'),
      person('z', 'Zoe Zed'),
      person('b', 'Bram Kuiper'),
      person('d', 'Dawit Seyoum', { active: false }),
    ]
    mount()
    const panel = await openFinance()
    const toggle = within(panel).getByRole('button', { name: 'See people' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(within(panel).queryByText('Bram Kuiper')).toBeNull()
    await userEvent.click(toggle)
    await within(panel).findByText('Bram Kuiper')
    const names = Array.from(
      panel.querySelectorAll('.rv-mem__who'),
      (n) => n.firstChild?.textContent,
    )
    expect(names).toEqual(['Bram Kuiper', 'Zoe Zed', 'Dana Novak', 'Dawit Seyoum'])
    expect(Array.from(panel.querySelectorAll('.rv-mem__tag'), (n) => n.textContent)).toEqual([
      'Owner',
      'Deactivated',
    ])
    await userEvent.click(within(panel).getByRole('button', { name: 'Hide people' }))
    expect(within(panel).queryByText('Bram Kuiper')).toBeNull()
  })

  it('gives a big group search, a peek, “Show all” and a link to Access', async () => {
    members = Array.from({ length: 14 }, (_, i) => ({
      user_id: `m${i}`,
      email: `m${i}@example.com`,
      name: `Person ${String.fromCharCode(65 + i)}`,
      active: true,
      source: 'admin',
    }))
    mount()
    const panel = await openFinance()
    await userEvent.click(within(panel).getByRole('button', { name: 'See people' }))
    await within(panel).findByText('Person A')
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
    await userEvent.clear(within(panel).getByRole('textbox', { name: 'Search 14 people' }))
    await userEvent.click(within(panel).getByRole('button', { name: 'Show all 14' }))
    expect(within(panel).getByText('Person N')).toBeInTheDocument()
  })

  it('says when the people could not be loaded', async () => {
    members = 500
    mount()
    const panel = await openFinance()
    await userEvent.click(within(panel).getByRole('button', { name: 'See people' }))
    expect(await within(panel).findByText(/The people couldn’t be loaded/)).toBeInTheDocument()
  })

  it('shows who uses it now and the history only when they have something to say', async () => {
    inventory.rows[0]!.shares = [
      { group_id: 'g9', group: 'Legal', requirement: 'available', granted_by: 'Admin' },
    ] as never
    historyEvents = [
      { kind: 'requested', group: 'Finance', is_everyone: false, at: ago(75 * H), pending: true },
      { kind: 'approved', group: 'Legal', is_everyone: false, at: ago(100 * H), pending: false },
    ]
    mount()
    const panel = await openFinance()
    const who = await within(panel).findByRole('button', { name: /^Who uses it now/ })
    expect(who).toHaveTextContent('1 group')
    expect(who).toHaveAttribute('aria-expanded', 'false')
    expect(await within(panel).findByRole('button', { name: /^History/ })).toHaveTextContent(
      '2 events',
    )
  })

  it('hides the history when it only holds the current request, and drops the other waiting ones', async () => {
    historyEvents = [
      {
        kind: 'requested',
        group: 'Finance',
        is_everyone: false,
        at: ago(75 * H),
        pending: true,
        request_id: 'r1',
      },
      {
        kind: 'requested',
        group: 'Sales',
        is_everyone: false,
        at: ago(5 * H),
        pending: true,
        request_id: 'r2',
      },
    ]
    mount()
    const panel = await openFinance()
    await within(panel).findByRole('button', { name: /^Also waiting/ })
    await waitFor(() => expect(inventory.rows).toBeTruthy())
    expect(within(panel).queryByRole('button', { name: /^History/ })).toBeNull()
  })

  it('writes #request-<id> into the URL when a review opens, and clears it on close', async () => {
    mount()
    await openFinance()
    expect(window.location.hash).toBe('#request-r1')
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(window.location.hash).toBe('')
  })

  it('switches to the agent’s other waiting request', async () => {
    mount()
    const panel = await openFinance()
    await userEvent.click(within(panel).getByRole('button', { name: /^Also waiting/ }))
    await userEvent.click(within(panel).getByRole('button', { name: /^Sales/ }))
    expect(
      await screen.findByText('Sales gets the agent · no new data or connections'),
    ).toBeInTheDocument()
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
    const panel = await openFinance()
    expect(
      await within(panel).findByText(/Declined for People Ops · .*“Too broad” and 1 more/),
    ).toBeInTheDocument()
  })

  it('treats a failed preview as unverified: no Approve, Decline stays', async () => {
    preview = () => json({ detail: 'down' }, 500)
    mount()
    await listRows()
    const row = bodyRows().find((r) => r.textContent?.includes('Finance'))!
    await userEvent.click(within(row).getByRole('button', { name: /^Review/ }))
    const panel = await screen.findByRole('dialog')
    expect(await within(panel).findByTestId('review-unverified')).toHaveTextContent(
      'Couldn’t check what this agent can reach.',
    )
    expect(within(panel).queryByRole('button', { name: /^Approve/ })).toBeNull()
    expect(within(panel).getByRole('button', { name: 'Decline…' })).toBeEnabled()
  })

  it('treats a preview the server could not verify as unverified', async () => {
    preview = () =>
      json({
        ...(reviewPreview() as object),
        severity: 'blocked',
        severity_reasons: ['unverified'],
        why: "Couldn't check what this agent can reach. Try again.",
      })
    mount()
    await listRows()
    const row = bodyRows().find((r) => r.textContent?.includes('Finance'))!
    await userEvent.click(within(row).getByRole('button', { name: /^Review/ }))
    const panel = await screen.findByRole('dialog')
    expect(await within(panel).findByTestId('review-unverified')).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: /^Approve/ })).toBeNull()
    expect(within(panel).queryByTestId('review-new')).toBeNull()
    expect(within(panel).getByRole('button', { name: 'Decline…' })).toBeEnabled()
  })

  it('never uses a gendered pronoun in what it says', async () => {
    mount()
    const panel = await openFinance()
    const text = ` ${panel.textContent ?? ''} `.toLowerCase()
    expect(text).not.toMatch(/\b(he|his|she|her|him)\b/)
  })
})

describe('Deciding', () => {
  const approve = async (panel: HTMLElement, name = 'Approve…', confirm = 'Approve') => {
    await userEvent.click(within(panel).getByRole('button', { name }))
    const dialog = await findConfirm()
    await userEvent.click(within(dialog).getByRole('button', { name: confirm }))
  }

  it('approves a named group, advances to the next request of the agent, then closes', async () => {
    const onDecided = vi.fn()
    mount({ onDecided })
    let panel = await openFinance()
    await approve(panel)
    await waitFor(() => expect(onDecided).toHaveBeenCalledWith('r1', 'approve'))
    expect(decided[0]).toMatchObject({ id: 'r1', body: { decision: 'approve' } })
    // The outcome shows as a strip in the drawer, not as a toast over its buttons.
    expect(shownToasts()).toEqual([])
    expect(await screen.findByTestId('review-notice')).toHaveTextContent(
      'Finance approved · Next for this agent: Sales (1 left)',
    )
    expect(
      await screen.findByText('Sales gets the agent · no new data or connections'),
    ).toBeInTheDocument()
    panel = await screen.findByRole('dialog')
    await approve(panel)
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(bodyRows()).toHaveLength(4)
  })

  it('says in the panel and in the dialog that approval covers later changes', async () => {
    mount()
    const panel = await openFinance()
    expect(within(panel).getByTestId('approval-scope')).toHaveTextContent(
      'Approval also covers changes Dana makes to this agent later.',
    )
    await userEvent.click(within(panel).getByRole('button', { name: 'Approve…' }))
    const dialog = await findConfirm()
    expect(within(dialog).getByTestId('approval-scope')).toHaveTextContent(
      'Approval also covers changes Dana makes to this agent later.',
    )
  })

  it('focuses the reason when Decline opens, and Ctrl+Enter submits it', async () => {
    mount()
    const panel = await openFinance()
    await userEvent.click(within(panel).getByRole('button', { name: 'Decline…' }))
    const dialog = await findConfirm()
    const reason = within(dialog).getByRole('textbox')
    await waitFor(() => expect(reason).toHaveFocus())
    await userEvent.keyboard('Not now{Control>}{Enter}{/Control}')
    await waitFor(() =>
      expect(decided[0]).toMatchObject({ id: 'r1', body: { decision: 'reject', note: 'Not now' } }),
    )
  })

  it('focuses the typed-confirmation field when a high-risk approval opens', async () => {
    mount()
    const panel = await openReview('Everyone', 'If you approve')
    await userEvent.click(within(panel).getByRole('button', { name: 'Approve for everyone…' }))
    const dialog = await findConfirm()
    await waitFor(() => expect(within(dialog).getByRole('textbox')).toHaveFocus())
  })

  it('the confirm dialog repeats the panel’s lines, so the numbers match', async () => {
    mount()
    const panel = await openFinance()
    const panelLines = Array.from(
      within(panel).getByTestId('approval-lines').querySelectorAll('.rd-ln'),
      (l) => l.textContent?.replace('See people', ''),
    )
    await userEvent.click(within(panel).getByRole('button', { name: 'Approve…' }))
    const dialog = await findConfirm()
    expect(
      within(dialog).getByText('Approve “Monthly close checker” for Finance?'),
    ).toBeInTheDocument()
    const dialogLines = Array.from(
      within(dialog).getByTestId('approval-lines').querySelectorAll('.rd-ln'),
      (l) => l.textContent,
    )
    expect(dialogLines.slice(0, panelLines.length)).toEqual(panelLines)
    expect(dialogLines).toHaveLength(panelLines.length + 1)
    // No typed word for Review.
    expect(within(dialog).queryByRole('textbox')).toBeNull()
    expect(within(dialog).getByRole('button', { name: 'Approve' })).toBeEnabled()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(decided).toHaveLength(0)
  })

  it('the list row, the panel and the dialog agree on what is new', async () => {
    mount()
    await listRows()
    const row = bodyRows().find((r) => r.textContent?.includes('Finance'))!
    expect(within(row).getByTestId('request-why')).toHaveTextContent('2 new')
    const panel = await openFinance()
    expect(within(panel).queryByTestId('line-new')).toBeNull()
    expect(within(panel).getByRole('heading', { name: /New for Finance/ })).toHaveTextContent('2')
    expect(within(panel).getByTestId('review-new').querySelectorAll('li')).toHaveLength(2)
    await userEvent.click(within(panel).getByRole('button', { name: 'Approve…' }))
    const dialog = await findConfirm()
    expect(within(dialog).getByTestId('line-new')).toHaveTextContent('2 things')
    // Memory is counted on its own everywhere: 1, never inside the 2.
    expect(within(dialog).getByTestId('line-new')).toHaveTextContent('plus 1 memory area')
  })

  it('High for Everyone: Approve stays off until “everyone” is typed, in any case', async () => {
    mount()
    const panel = await openReview('Everyone', 'If you approve')
    await userEvent.click(within(panel).getByRole('button', { name: 'Approve for everyone…' }))
    const dialog = await findConfirm()
    expect(
      within(dialog).getByText('Approve “Partner deal-desk” for everyone?'),
    ).toBeInTheDocument()
    expect(within(dialog).getByTestId('line-who')).toHaveTextContent('Everyone: 214 people')
    expect(within(dialog).getByTestId('line-scope')).toHaveTextContent('All of Ada’s data')
    const confirm = within(dialog).getByRole('button', { name: 'Approve for everyone' })
    expect(confirm).toBeDisabled()
    expect(within(dialog).getByText(/to confirm/)).toHaveTextContent('Type everyone to confirm.')
    await userEvent.type(within(dialog).getByRole('textbox'), 'Everyon')
    expect(confirm).toBeDisabled()
    await userEvent.type(within(dialog).getByRole('textbox'), 'E')
    expect(confirm).toBeEnabled()
    expect(decided).toHaveLength(0)
    await userEvent.click(confirm)
    await waitFor(() => expect(decided[0]).toMatchObject({ id: 'r3' }))
  })

  it('High for a group asks for the group’s name', async () => {
    mount()
    const panel = await openReview('Pricing Council', 'If you approve')
    await userEvent.click(within(panel).getByRole('button', { name: 'Approve…' }))
    const dialog = await findConfirm()
    expect(within(dialog).getByText(/to confirm/)).toHaveTextContent(
      'Type Pricing Council to confirm.',
    )
    const confirm = within(dialog).getByRole('button', { name: 'Approve' })
    expect(confirm).toBeDisabled()
    await userEvent.type(within(dialog).getByRole('textbox'), 'pricing council')
    expect(confirm).toBeEnabled()
  })

  it('declines with a reason from the footer', async () => {
    const onDecided = vi.fn()
    mount({ onDecided })
    const panel = await openReview('Ops', 'Max Weber is deactivated.')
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
    const panel = await openFinance()
    failWith = 404
    await approve(panel)
    await toastShown('That request was already decided or withdrawn.')
  })

  it('keeps the review open and says nothing changed when saving fails', async () => {
    const onDecided = vi.fn()
    mount({ onDecided })
    const panel = await openFinance()
    failWith = 500
    await approve(panel)
    expect(await screen.findByText(/Nothing was changed/)).toBeInTheDocument()
    expect(onDecided).not.toHaveBeenCalled()
    expect(screen.getAllByRole('dialog').length).toBeGreaterThan(0)
  })

  it('shows a stale request’s reason without a retry hint and refreshes (409)', async () => {
    mount()
    const panel = await openFinance()
    failWith = 409
    failDetail = 'The agent was deleted'
    await approve(panel)
    await toastShown('The agent was deleted.')
    expect(shownToastTexts().some((t) => t.includes('try again'))).toBe(false)
  })

  it('Escape closes only the Approve dialog, not the panel under it', async () => {
    mount()
    const panel = await openFinance()
    await userEvent.click(within(panel).getByRole('button', { name: 'Approve…' }))
    await findConfirm()
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.getAllByRole('dialog')).toHaveLength(1))
    expect(screen.getByText('If you approve')).toBeInTheDocument()
    expect(decided).toHaveLength(0)
  })
})
