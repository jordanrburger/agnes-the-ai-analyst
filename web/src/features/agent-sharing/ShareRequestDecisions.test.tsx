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
          reach: { ...REACH, knowledge: 0, plugins: 0 },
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
  toasts.length = 0
  vi.stubGlobal('appToast', (opts: { msg: string }) => toasts.push(opts.msg))
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const { pathname } = new URL(req.url)
    if (req.method === 'GET' && pathname === '/api/admin/agents') return json(inventory)
    if (req.method === 'GET' && pathname.endsWith('/sharing-history')) return json({ events: [] })
    if (req.method === 'PATCH' && pathname.startsWith('/api/admin/share-requests/')) {
      if (failWith) return json({ detail: 'nope' }, failWith)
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
const bodyRows = () => screen.getAllByRole('row', { hidden: true }).slice(1)
const rows = async () => {
  await screen.findByTestId('request-summary')
  return bodyRows()
}

describe('ShareRequestDecisions list', () => {
  it('shows one row per request, oldest first, with who, agent, chips and waiting time', async () => {
    mount()
    const list = await rows()
    expect(list.map((r) => r.querySelector('td')?.firstElementChild?.textContent)).toEqual([
      'Finance',
      'Everyone',
      'Sales',
      'Ops',
    ])
    const [finance, everyone, sales, ops] = list as [
      HTMLElement,
      HTMLElement,
      HTMLElement,
      HTMLElement,
    ]
    expect(within(finance).getByText('12 people')).toBeInTheDocument()
    expect(within(finance).getByText('Monthly close checker')).toBeInTheDocument()
    expect(within(finance).getByText('Dana Novak · Ready')).toBeInTheDocument()
    expect(within(finance).getByText('3 days')).toBeInTheDocument()
    expect(within(finance).getByText('2 knowledge')).toBeInTheDocument()
    expect(within(finance).getByText('3 tools')).toBeInTheDocument()
    expect(within(everyone).getByText('214 people')).toBeInTheDocument()
    expect(within(everyone).getByText('1 day')).toBeInTheDocument()
    expect(within(sales).getByText('5 h')).toBeInTheDocument()
    expect(within(ops).getByText('<1 h')).toBeInTheDocument()
    expect(within(ops).getByText('1 person')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Approve/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /^Decline/ })).toBeNull()
  })

  it('shows the right chips for each state', async () => {
    mount()
    const [finance, everyone, , ops] = (await rows()) as [
      HTMLElement,
      HTMLElement,
      HTMLElement,
      HTMLElement,
    ]
    expect(within(finance).queryByText('Draft')).toBeNull()
    expect(within(finance).queryByText('Nothing attached')).toBeNull()
    expect(
      within(everyone).getByText('Everyone', { selector: '[data-slot="badge-label"]' }),
    ).toBeInTheDocument()
    expect(within(everyone).getByText('All of Ada’s data')).toBeInTheDocument()
    expect(within(everyone).getByText('All of Ada’s connections')).toBeInTheDocument()
    expect(within(ops).getByText('Draft')).toBeInTheDocument()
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

  it('filters: closer look, everyone, waiting over 2 days, with counts', async () => {
    mount()
    await rows()
    const filters = screen.getByRole('radiogroup', { name: 'Filter requests' })
    expect(
      within(filters).getByRole('radio', { name: 'Needs a closer look 1' }),
    ).toBeInTheDocument()
    expect(within(filters).getByRole('radio', { name: 'Everyone 1' })).toBeInTheDocument()
    expect(
      within(filters).getByRole('radio', { name: 'Waiting over 2 days 1' }),
    ).toBeInTheDocument()

    await userEvent.click(within(filters).getByRole('radio', { name: /Needs a closer look/ }))
    expect(await rows()).toHaveLength(1)
    expect(screen.getByText('Partner deal-desk')).toBeInTheDocument()

    await userEvent.click(within(filters).getByRole('radio', { name: /Waiting over 2 days/ }))
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('Monthly close checker')).toBeInTheDocument()

    await userEvent.click(within(filters).getByRole('radio', { name: /^Everyone/ }))
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('Partner deal-desk')).toBeInTheDocument()

    await userEvent.click(within(filters).getByRole('radio', { name: 'All' }))
    expect(bodyRows()).toHaveLength(4)
  })

  it('has a calm empty filtered state', async () => {
    inventory.rows = inventory.rows.slice(0, 1)
    inventory.rows[0]!.pending_shares = [request('r2', 'Sales', ago(5 * H))]
    mount()
    await rows()
    await userEvent.click(screen.getByRole('radio', { name: /Everyone/ }))
    expect(
      await screen.findByText('Nothing here. Clear the filter to see all requests.'),
    ).toBeInTheDocument()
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
    expect(within(panel).getByText('Let Finance use “Monthly close checker”?')).toBeInTheDocument()
    expect(
      within(panel).getByText('Asked by Dana Novak · waiting 3 days · 12 people in Finance'),
    ).toBeInTheDocument()
    expect(
      within(panel).getByText(
        /Finance members would use this agent with Dana’s access, limited to what’s below/,
      ),
    ).toBeInTheDocument()
    expect(within(panel).getByText('Data')).toBeInTheDocument()
    expect(within(panel).getAllByText('Only what’s attached')).toHaveLength(4)
    expect(within(panel).getByText('Dana gets a notification either way.')).toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Approve for Finance' })).toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Decline…' })).toBeInTheDocument()
    expect(within(panel).getByText('Also waiting for this agent')).toBeInTheDocument()
  })

  it('opens the review from the keyboard', async () => {
    mount()
    await rows()
    const button = screen.getByRole('button', {
      name: 'Review “Monthly close checker” for Finance',
    })
    button.focus()
    await userEvent.keyboard('{Enter}')
    expect(await screen.findByText('Let Finance use “Monthly close checker”?')).toBeInTheDocument()
  })

  it('names what an everyone request opens up', async () => {
    mount()
    const list = await rows()
    await userEvent.click(within(list[1]!).getByText('214 people'))
    const panel = await screen.findByRole('dialog')
    expect(within(panel).getByText('Let everyone use “Partner deal-desk”?')).toBeInTheDocument()
    expect(within(panel).getAllByText('Everything Ada has')).toHaveLength(2)
    expect(within(panel).getByRole('button', { name: 'Approve for everyone' })).toBeInTheDocument()
  })

  it('switches to the agent’s other waiting request', async () => {
    mount()
    const [finance] = await rows()
    await userEvent.click(within(finance!).getByText('12 people'))
    const panel = await screen.findByRole('dialog')
    await userEvent.click(within(panel).getByRole('button', { name: /^Sales/ }))
    expect(await screen.findByText('Let Sales use “Monthly close checker”?')).toBeInTheDocument()
  })

  it('opens the review for #request-<id>', async () => {
    mount({}, 'request-r2')
    expect(await screen.findByText('Let Sales use “Monthly close checker”?')).toBeInTheDocument()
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
    await userEvent.click(within(panel).getByRole('button', { name: 'Approve for Finance' }))
    await waitFor(() => expect(onDecided).toHaveBeenCalledWith('r1', 'approve'))
    expect(decided[0]).toMatchObject({ id: 'r1', body: { decision: 'approve' } })
    expect(toasts).toContain(
      'Finance can now use “Monthly close checker”. Dana gets a notification.',
    )
    expect(await screen.findByText('Let Sales use “Monthly close checker”?')).toBeInTheDocument()
    await waitFor(() => expect(bodyRows()).toHaveLength(3))

    panel = await screen.findByRole('dialog')
    await userEvent.click(within(panel).getByRole('button', { name: 'Approve for Sales' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(bodyRows()).toHaveLength(2)
  })

  it('asks before approving for everyone', async () => {
    mount()
    const list = await rows()
    await userEvent.click(within(list[1]!).getByText('214 people'))
    const panel = await screen.findByRole('dialog')
    await userEvent.click(within(panel).getByRole('button', { name: 'Approve for everyone' }))
    const confirm = await findConfirm()
    expect(within(confirm).getByText('Let everyone use “Partner deal-desk”?')).toBeInTheDocument()
    expect(decided).toHaveLength(0)
    await userEvent.click(within(confirm).getByRole('button', { name: 'Let everyone use it' }))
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
    await userEvent.click(within(panel).getByRole('button', { name: 'Approve for Finance' }))
    await waitFor(() => expect(toasts).toContain('That request was already decided or withdrawn.'))
  })

  it('keeps the review open and says nothing changed when saving fails', async () => {
    const onDecided = vi.fn()
    mount({ onDecided })
    const [finance] = await rows()
    await userEvent.click(within(finance!).getByText('12 people'))
    const panel = await screen.findByRole('dialog')
    failWith = 500
    await userEvent.click(within(panel).getByRole('button', { name: 'Approve for Finance' }))
    await waitFor(() => expect(toasts.some((t) => t.includes('Nothing was changed'))).toBe(true))
    expect(onDecided).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })
})
