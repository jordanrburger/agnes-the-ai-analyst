import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function decision(id: string, title: string, over: Record<string, unknown> = {}) {
  return {
    id,
    title,
    statement: `${title}.`,
    binding: true,
    status: 'active',
    can_confirm: false,
    can_manage: false,
    confirmed_at: null,
    decided_at: '2026-10-03T09:00:00Z',
    decided_by_name: 'Olga Petrova',
    decided_by_user_id: 'u-olga',
    domain_id: 'd-finance',
    domain_name: 'Finance',
    question_key: null,
    rationale: null,
    reaffirmed_at: null,
    reaffirmed_by: null,
    recorded_at: '2026-10-03T09:00:00Z',
    recorded_by: 'u-olga',
    reject_note: null,
    rejected_at: null,
    rejected_by: null,
    request_id: null,
    retire_reason: null,
    retired_at: null,
    retired_by: null,
    review_by: null,
    review_overdue: false,
    source_refs: [],
    superseded_at: null,
    supersedes: null,
    supersedes_id: null,
    settles: [],
    settles_count: 0,
    ...over,
  }
}

function request(id: string, question: string, over: Record<string, unknown> = {}) {
  return {
    id,
    question,
    context: 'Deals keep stalling.',
    readings: [],
    domain_id: 'd-sales',
    domain_name: 'Sales',
    origin: 'person',
    origin_ref: null,
    status: 'open',
    pending_decision_id: null,
    requested_by: 'u-nora',
    requested_by_name: 'Nora Lind',
    requested_at: '2026-10-05T09:00:00Z',
    requested_via: 'web',
    confirmed_at: null,
    decision_id: null,
    decision: null,
    decided_at: null,
    linked_by: null,
    closed_by: null,
    closed_at: null,
    close_note: null,
    votes: 2,
    voted: false,
    unowned: false,
    decider_names: ['Dana Novak'],
    decider_ids: ['u-dana'],
    can_decide: false,
    can_confirm: false,
    can_withdraw: false,
    ...over,
  }
}

interface World {
  decisions: ReturnType<typeof decision>[]
  requests: ReturnType<typeof request>[]
  domainIds: string[] | null
  scopes: string[]
  votes: string[]
  firstPageOnly: boolean
  confirms: string[]
}

let world: World

const FISCAL = 'Fiscal year starts 1 February'
const DISCOUNT = 'Discounts above 20% need deal desk approval'
const EXPENSES = 'Travel budget is 1,000 EUR'
const QUESTION = 'Who approves discounts above 30%?'
const HEDGE = 'Do we hedge currency exposure?'

function seed(): World {
  return {
    decisions: [
      decision('d1', FISCAL, { rationale: 'Finance closes the books in January.' }),
      decision('d2', DISCOUNT, {
        status: 'pending',
        binding: false,
        decided_by_name: 'Dana Novak',
        decided_by_user_id: 'u-dana',
        domain_id: 'd-sales',
        domain_name: 'Sales',
      }),
      decision('d3', EXPENSES, { status: 'superseded', binding: false }),
      decision('d4', 'Travel budget is 1,500 EUR', { supersedes_id: 'd3' }),
    ],
    requests: [
      request('r1', QUESTION),
      request('r2', HEDGE, {
        domain_id: 'd-finance',
        domain_name: 'Finance',
        votes: 1,
        voted: true,
        decider_ids: ['u-lea'],
        decider_names: ['Lea Moreau'],
      }),
      request('r3', 'Which CRM do we use?', {
        status: 'decided',
        decided_at: '2026-10-06T09:00:00Z',
      }),
    ],
    domainIds: [],
    scopes: [],
    votes: [],
    firstPageOnly: false,
    confirms: [],
  }
}

beforeEach(() => {
  world = seed()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const asked = new Request(input, init)
    const url = new URL(asked.url)
    const method = asked.method.toUpperCase()
    if (url.pathname === '/api/decisions') {
      const status = url.searchParams.get('status')
      const shown = world.decisions.filter(
        (row) => status !== 'pending' || row.status === 'pending',
      )
      const hidden = world.firstPageOnly && status === 'all'
      return json({
        items: hidden ? shown.filter((row) => row.status !== 'pending') : shown,
        has_more: hidden,
        decision_domain_ids: world.domainIds,
        decision_domains: [],
      })
    }
    if (url.pathname === '/api/decision-requests') {
      world.scopes.push(url.searchParams.get('scope') ?? '')
      const status = url.searchParams.get('status')
      return json({
        items: world.requests.filter((row) => status === 'all' || row.status === status),
        has_more: false,
      })
    }
    const vote = url.pathname.match(/^\/api\/decision-requests\/(.+)\/votes$/)
    if (vote && method === 'POST') {
      world.votes.push(vote[1]!)
      return json(request(vote[1]!, QUESTION, { voted: true }))
    }
    const confirm = url.pathname.match(/^\/api\/decisions\/(.+)\/confirmation$/)
    if (confirm && method === 'POST') {
      world.confirms.push(confirm[1]!)
      return json(decision(confirm[1]!, DISCOUNT))
    }
    const one = url.pathname.match(/^\/api\/decisions\/([^/]+)$/)
    if (one && method === 'GET') {
      const found = world.decisions.find((row) => row.id === one[1])
      return found ? json(found) : json({ detail: 'not found' }, 404)
    }
    const oneRequest = url.pathname.match(/^\/api\/decision-requests\/([^/]+)$/)
    if (oneRequest && method === 'GET') {
      const found = world.requests.find((row) => row.id === oneRequest[1])
      return found ? json(found) : json({ detail: 'not found' }, 404)
    }
    return json({ detail: `unhandled ${url.pathname}` }, 500)
  })
  window.localStorage.clear()
})
afterEach(() => vi.unstubAllGlobals())

function mount(
  path: string,
  options: { user?: Partial<Bootstrap['user']>; knowledge?: boolean } = {},
) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: {
      id: 'u-pat',
      email: 'pat@example.com',
      name: 'Pat',
      is_admin: false,
      ...options.user,
    },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: path.split('?')[0]!,
    routes: [{ path: path.split('?')[0]!, spa: true }],
    switches: {
      plugins_destination: true,
      agents_inbox_next: false,
      knowledge: options.knowledge ?? true,
    },
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

async function unfold(name: RegExp) {
  await userEvent.click(await screen.findByRole('button', { name }))
}

describe('Knowledge decisions list', () => {
  it('groups decisions and requests by state, with the shared status words', async () => {
    mount('/knowledge/decisions')
    expect(await screen.findByText(FISCAL)).toBeInTheDocument()
    expect(screen.getByText('Travel budget is 1,500 EUR')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /In progress/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /History/ })).toBeInTheDocument()
    expect(screen.queryByText(DISCOUNT)).not.toBeInTheDocument()
    expect(screen.queryByText(QUESTION)).not.toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'Status' })).toBeInTheDocument()
    expect(screen.getAllByText('Agreed').length).toBeGreaterThan(1)

    await unfold(/In progress/)
    expect(screen.getByText(DISCOUNT)).toBeInTheDocument()
    expect(screen.getByText(QUESTION)).toBeInTheDocument()
    expect(screen.getByText(HEDGE)).toBeInTheDocument()
    expect(screen.getAllByText(/^Waiting on Dana Novak/).length).toBeGreaterThan(0)
    expect(screen.getAllByText('Deals keep stalling.').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Asked by Nora Lind').length).toBeGreaterThan(0)

    await unfold(/History/)
    expect(screen.getByText(EXPENSES)).toBeInTheDocument()
    expect(screen.getByText('Which CRM do we use?')).toBeInTheDocument()
    expect(screen.getByText('Replaced')).toBeInTheDocument()
    expect(screen.getByText('Decided')).toBeInTheDocument()
    expect(screen.queryByText('Binding')).not.toBeInTheDocument()
  })

  it('shows a status for every row whatever the grouping', async () => {
    mount('/knowledge/decisions')
    await screen.findByText(FISCAL)
    await userEvent.click(screen.getByRole('button', { name: 'Display' }))
    await userEvent.click(await screen.findByRole('combobox', { name: /Grouping/ }))
    await userEvent.click(await screen.findByRole('option', { name: 'Subject' }))
    await userEvent.keyboard('{Escape}')
    expect((await screen.findAllByText('Agreed')).length).toBeGreaterThan(1)
    expect(screen.getAllByText(/^Waiting on/).length).toBeGreaterThan(0)
  })

  it('pins Needs you above the other groups and counts it in the sidebar', async () => {
    world.domainIds = ['d-sales']
    world.decisions[1] = decision('d2', DISCOUNT, {
      status: 'pending',
      binding: false,
      can_confirm: true,
      decided_by_user_id: 'u-dana',
      domain_name: 'Sales',
    })
    mount('/knowledge/decisions', { user: { id: 'u-dana' } })
    expect(await screen.findByRole('button', { name: /Needs you/ })).toBeInTheDocument()
    expect(screen.getByText(DISCOUNT)).toBeInTheDocument()
    expect(screen.getAllByText('Waiting on you to confirm').length).toBeGreaterThan(0)
    const nav = screen.getByRole('navigation', { name: 'Knowledge' })
    await waitFor(() =>
      expect(within(nav).getByRole('link', { name: /Needs review/ })).toHaveTextContent(/\d/),
    )
  })

  it('filters across both kinds by area and by kind', async () => {
    mount('/knowledge/decisions')
    await unfold(/In progress/)
    await userEvent.click(await screen.findByRole('button', { name: 'Filter' }))
    expect(await screen.findByRole('button', { name: /^Subject/ })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /^Kind/ }))
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Request' }))
    await waitFor(() => expect(screen.queryByText(FISCAL)).not.toBeInTheDocument())
    expect(screen.getByText(QUESTION)).toBeInTheDocument()
    expect(screen.queryByText(DISCOUNT)).not.toBeInTheDocument()
  })

  it('offers Record a decision only to people who hold decision rights', async () => {
    mount('/knowledge/decisions')
    await screen.findByText(FISCAL)
    expect(screen.queryByRole('link', { name: 'Record a decision' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Ask for a decision' })).toHaveAttribute(
      'href',
      '/decisions/requests/new',
    )
    expect(screen.queryByRole('link', { name: 'Decision requests' })).not.toBeInTheDocument()
  })

  it('gives deciders both header actions and the routed requests', async () => {
    world.domainIds = ['d-sales']
    mount('/knowledge/decisions', { user: { id: 'u-dana' } })
    expect(await screen.findByRole('link', { name: 'Record a decision' })).toHaveAttribute(
      'href',
      '/decisions/new',
    )
    expect(screen.getByRole('link', { name: 'Ask for a decision' })).toBeInTheDocument()
    await waitFor(() => expect([...new Set(world.scopes)].sort()).toEqual(['mine', 'routed']))
  })

  it('asks admins for every request', async () => {
    world.domainIds = null
    mount('/knowledge/decisions', { user: { is_admin: true } })
    await screen.findByRole('link', { name: 'Record a decision' })
    await waitFor(() => expect([...new Set(world.scopes)].sort()).toEqual(['all', 'mine']))
  })

  it('adds Needs my action only when something waits for the viewer', async () => {
    mount('/knowledge/decisions')
    await screen.findByText(FISCAL)
    await userEvent.click(screen.getByRole('button', { name: 'Filter' }))
    await screen.findByRole('button', { name: /^Kind/ })
    expect(screen.queryByRole('checkbox', { name: 'Needs you' })).not.toBeInTheDocument()
  })

  it('filters to what needs the viewer: a decision to confirm and a request to decide', async () => {
    world.domainIds = ['d-sales']
    world.decisions[1] = decision('d2', DISCOUNT, {
      status: 'pending',
      binding: false,
      can_confirm: true,
      decided_by_name: 'Dana Novak',
      decided_by_user_id: 'u-dana',
      domain_id: 'd-sales',
      domain_name: 'Sales',
    })
    world.requests[0] = request('r1', QUESTION, { can_decide: true })
    mount('/knowledge/decisions', { user: { id: 'u-dana' } })
    await screen.findByText(FISCAL)
    await userEvent.click(screen.getByRole('button', { name: 'Filter' }))
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Needs you' }))
    await waitFor(() => expect(screen.queryByText(FISCAL)).not.toBeInTheDocument())
    expect(screen.getByText(DISCOUNT)).toBeInTheDocument()
    expect(screen.getByText(QUESTION)).toBeInTheDocument()
    expect(screen.queryByText(HEDGE)).not.toBeInTheDocument()
  })

  it('finds waiting items that are not on the first page of history', async () => {
    world.firstPageOnly = true
    world.domainIds = ['d-sales']
    world.decisions[1] = decision('d2', DISCOUNT, {
      status: 'pending',
      binding: false,
      can_confirm: true,
      decided_by_user_id: 'u-dana',
      decided_at: '2024-01-02T00:00:00Z',
      domain_id: 'd-sales',
      domain_name: 'Sales',
    })
    world.requests[0] = request('r1', QUESTION, {
      can_decide: true,
      requested_at: '2024-01-03T00:00:00Z',
    })
    mount('/knowledge/decisions', { user: { id: 'u-dana' } })
    await screen.findByText(FISCAL)
    expect(screen.getByRole('button', { name: 'Load more' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Filter' }))
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Needs you' }))
    await waitFor(() => expect(screen.queryByText(FISCAL)).not.toBeInTheDocument())
    expect(screen.getByText(DISCOUNT)).toBeInTheDocument()
    expect(screen.getByText(QUESTION)).toBeInTheDocument()
  })

  it('shows who can record one when there is nothing yet', async () => {
    world.decisions = []
    world.requests = []
    mount('/knowledge/decisions')
    expect(await screen.findByText('No decisions yet')).toBeInTheDocument()
    expect(screen.getByText(/Ask for a decision if one is missing/)).toBeInTheDocument()
  })

  it('links the empty state to Record a decision for people who decide', async () => {
    world.decisions = []
    world.requests = []
    world.domainIds = ['d-sales']
    mount('/knowledge/decisions')
    expect(await screen.findByText('No decisions yet')).toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: 'Record a decision' }).length).toBeGreaterThan(1)
  })

  it('keeps the decisions when requests cannot load', async () => {
    const real = globalThis.fetch
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      if (new URL(new Request(input, init).url).pathname === '/api/decision-requests')
        return json({ detail: 'boom' }, 500)
      return real(input, init)
    })
    mount('/knowledge/decisions')
    expect(await screen.findByText(FISCAL)).toBeInTheDocument()
    expect(await screen.findByText(/Decision requests could not load/)).toBeInTheDocument()
  })
})

describe('Knowledge decisions panel', () => {
  it('opens a decision from its row and says plainly who must confirm', async () => {
    world.decisions[1] = decision('d2', DISCOUNT, {
      status: 'pending',
      binding: false,
      decided_by_name: 'Tomas Berg',
      decided_by_user_id: 'u-tomas',
      domain_name: 'Sales',
      rationale: 'Big discounts anchor prices.',
      settles_count: 2,
      settles: [{ id: 'm1', title: 'Discounts are free for everyone' }],
    })
    const router = mount('/knowledge/decisions')
    await unfold(/In progress/)
    await userEvent.click(await screen.findByRole('link', { name: DISCOUNT }))
    await waitFor(() => expect(router.state.location.search).toMatchObject({ sel: 'decision:d2' }))
    const panel = await screen.findByRole('dialog', { name: DISCOUNT })
    expect(within(panel).getByText('Waiting on Tomas Berg to confirm')).toBeInTheDocument()
    expect(within(panel).getByText('Decision · Sales')).toBeInTheDocument()
    expect(within(panel).queryByText('Waiting on you')).not.toBeInTheDocument()
    expect(within(panel).getByText('Big discounts anchor prices.')).toBeInTheDocument()
    expect(within(panel).getByText('Settles 2 memory items')).toBeInTheDocument()
    expect(within(panel).getByText('Discounts are free for everyone')).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: 'Confirm' })).not.toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Ask Agnes about it' })).toBeInTheDocument()
    expect(within(panel).getByText('Something wrong or missing?')).toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Report or ask' })).toBeInTheDocument()
    await userEvent.click(within(panel).getByRole('button', { name: 'More actions' }))
    expect(await screen.findByRole('menuitem', { name: 'Open full page' })).toHaveAttribute(
      'href',
      '/decisions/d2',
    )
    expect(screen.getByRole('menuitem', { name: 'Copy link' })).toBeInTheDocument()
  })

  it('lets the named decider confirm, after a confirmation dialog', async () => {
    world.decisions[1] = decision('d2', DISCOUNT, {
      status: 'pending',
      binding: false,
      can_confirm: true,
      decided_by_name: 'Dana Novak',
      decided_by_user_id: 'u-dana',
    })
    mount('/knowledge/decisions?sel=decision:d2', { user: { id: 'u-dana' } })
    const panel = await screen.findByRole('dialog', { name: DISCOUNT })
    expect(within(panel).getByText('Waiting on you')).toBeInTheDocument()
    expect(within(panel).getByText(/Confirm it to make it binding/)).toBeInTheDocument()
    expect(
      within(panel).queryByRole('button', { name: 'Ask Agnes about it' }),
    ).not.toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: 'Report or ask' })).toBeInTheDocument()
    await userEvent.click(within(panel).getByRole('button', { name: 'Confirm' }))
    const dialog = await screen.findByRole('dialog', { name: 'Confirm this decision?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }))
    await waitFor(() => expect(world.confirms).toEqual(['d2']))
  })

  it('offers Reaffirm and a menu to people who manage an agreed decision', async () => {
    world.decisions[0] = decision('d1', FISCAL, { can_manage: true, review_by: '2027-01-31' })
    mount('/knowledge/decisions?sel=decision:d1', { user: { id: 'u-olga' } })
    const panel = await screen.findByRole('dialog', { name: FISCAL })
    expect(within(panel).getByText('Decided by')).toBeInTheDocument()
    expect(within(panel).getByText(/^You, .*2026$/)).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: 'Reaffirm' })).not.toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Ask Agnes about it' })).toBeInTheDocument()
    await userEvent.click(within(panel).getByRole('button', { name: 'More actions' }))
    expect(await screen.findByRole('menuitem', { name: /Reaffirm/ })).toBeInTheDocument()
    expect(await screen.findByRole('menuitem', { name: /Supersede/ })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /Retire/ })).toBeInTheDocument()
  })

  it('names the decision that replaced a superseded one', async () => {
    mount('/knowledge/decisions?sel=decision:d3')
    const panel = await screen.findByRole('dialog', { name: EXPENSES })
    expect(within(panel).getByText('Replaced')).toBeInTheDocument()
    expect(within(panel).getByRole('link', { name: 'Travel budget is 1,500 EUR' })).toHaveAttribute(
      'href',
      '/knowledge/decisions?sel=decision%3Ad4',
    )
  })

  it('opens a request for any viewer, with a vote they can add', async () => {
    mount('/knowledge/decisions?sel=request:r1')
    const panel = await screen.findByRole('dialog', { name: QUESTION })
    expect(within(panel).getByText('Waiting on Dana Novak to decide')).toBeInTheDocument()
    expect(within(panel).getByText('Dana Novak')).toBeInTheDocument()
    expect(within(panel).queryByText('No review date')).not.toBeInTheDocument()
    expect(within(panel).getByText('Nora Lind and 1 other')).toBeInTheDocument()
    expect(within(panel).queryByText(/people asked/)).not.toBeInTheDocument()
    expect(within(panel).getByText('Deals keep stalling.')).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: 'Decide' })).not.toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Report or ask' })).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: 'Add your vote' })).not.toBeInTheDocument()
    await userEvent.click(within(panel).getByRole('button', { name: 'More actions' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /Add your vote/ }))
    await userEvent.click(await screen.findByRole('button', { name: 'Add your vote' }))
    await waitFor(() => expect(world.votes).toEqual(['r1']))
    await userEvent.click(within(panel).getByRole('button', { name: 'More actions' }))
    expect(await screen.findByRole('menuitem', { name: 'Open full page' })).toHaveAttribute(
      'href',
      '/decisions/requests/r1',
    )
  })

  it('gives a decider the Decide button on a request in their area', async () => {
    world.domainIds = ['d-sales']
    world.requests[0] = request('r1', QUESTION, { can_decide: true })
    mount('/knowledge/decisions?sel=request:r1', { user: { id: 'u-dana' } })
    const panel = await screen.findByRole('dialog', { name: QUESTION })
    expect(within(panel).getByRole('button', { name: 'Decide' })).toBeInTheDocument()
    expect(
      within(panel).queryByRole('button', { name: 'Ask Agnes about it' }),
    ).not.toBeInTheDocument()
    expect(within(panel).getByText('Waiting on you')).toBeInTheDocument()
    await userEvent.click(within(panel).getByRole('button', { name: 'More actions' }))
    expect(screen.queryByRole('menuitem', { name: /Add your vote/ })).not.toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Ask Agnes about it' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Report or ask' })).toBeInTheDocument()
  })

  it('never offers a vote to someone who can decide the request', async () => {
    world.domainIds = ['d-sales']
    world.requests[0] = request('r1', QUESTION, {
      can_decide: true,
      decider_names: ['Dana Novak', 'Lea Moreau'],
      decider_ids: ['u-dana', 'u-lea'],
    })
    mount('/knowledge/decisions?sel=request:r1', { user: { id: 'u-dana' } })
    expect(await screen.findByText(/You decide for this area/)).toBeInTheDocument()
    expect(screen.queryByText('Add your vote')).not.toBeInTheDocument()
  })

  it('does not offer a second vote on a request the viewer already backs', async () => {
    mount('/knowledge/decisions?sel=request:r2')
    const panel = await screen.findByRole('dialog', { name: HEDGE })
    expect(within(panel).queryByRole('button', { name: 'Add your vote' })).not.toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Ask Agnes about it' })).toBeInTheDocument()
  })

  it('puts Open, Open full page, Ask Agnes and Add your vote in the row menu of a request', async () => {
    mount('/knowledge/decisions')
    await unfold(/In progress/)
    await userEvent.click(await screen.findByRole('button', { name: `Actions for ${QUESTION}` }))
    expect(await screen.findByRole('menuitem', { name: 'Open' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Open full page' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Ask Agnes about it' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Add your vote' })).toBeInTheDocument()
  })
})

describe('Decision pages', () => {
  it('shows one button to the decider and keeps the rest in the menu', async () => {
    world.decisions[1] = decision('d2', DISCOUNT, {
      status: 'pending',
      binding: false,
      can_confirm: true,
      decided_by_user_id: 'u-dana',
    })
    mount('/decisions/d2', { user: { id: 'u-dana' } })
    expect(await screen.findByRole('button', { name: 'Confirm' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ask Agnes about it' })).not.toBeInTheDocument()
    expect(screen.getByText('Something wrong or missing?')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /More actions/ }))
    expect(await screen.findByRole('menuitem', { name: 'Ask Agnes about it' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Report or ask' })).toBeInTheDocument()
  })

  it('offers Ask Agnes alone to a viewer with no action on a request, and the vote in the menu', async () => {
    mount('/decisions/requests/r1')
    expect(await screen.findByRole('button', { name: 'Ask Agnes about it' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /I need this too/ })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /More actions/ }))
    expect(await screen.findByRole('menuitem', { name: /I need this too/ })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Report or ask' })).toBeInTheDocument()
    expect(screen.getByText('Nora Lind and 1 other')).toBeInTheDocument()
  })
})

describe('Decisions page with the Knowledge switch off', () => {
  it('stays the old list, with its own words and the requests button', async () => {
    mount('/decisions', { knowledge: false })
    expect(await screen.findByText(FISCAL)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Decision requests' })).toBeInTheDocument()
    expect(screen.getAllByText('Binding').length).toBeGreaterThan(0)
    expect(screen.queryByText(/^Decision request ·/)).not.toBeInTheDocument()
  })
})
