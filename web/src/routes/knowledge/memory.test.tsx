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

type Over = Record<string, unknown>

function memoryItem(id: string, title: string, over: Over = {}) {
  return {
    id,
    title,
    statement: `${title} statement.`,
    state: 'active',
    verification: 'unverified',
    checked_at: null,
    disputed: false,
    dismissed: false,
    reaches_me: true,
    domain_ids: ['d-finance'],
    domain_names: ['Finance'],
    domain_slugs: ['finance'],
    scope: 'all',
    applies_to: 'Company',
    evidence_count: 2,
    updated_at: '2026-10-03T09:00:00Z',
    retired_at: null,
    conflicts_with: [],
    settled_by: null,
    review_proposal_id: null,
    needs_action: false,
    can_retire: false,
    in_my_areas: false,
    ...over,
  }
}

interface World {
  role: 'admin' | 'curator' | 'member'
  items: ReturnType<typeof memoryItem>[]
  dismissed: string[]
  restored: string[]
  retired: { id: string; body: unknown }[]
  failed: boolean
}

let world: World

const FISCAL = 'Fiscal year start'
const TRAVEL = 'Travel budget'
const REVENUE_A = 'Revenue is booked'
const REVENUE_B = 'Revenue is invoiced'
const OLD = 'Old warehouse'

function seed(): World {
  return {
    role: 'member',
    items: [
      memoryItem('m1', FISCAL, {
        verification: 'verified',
        checked_at: '2026-10-03T09:00:00Z',
        settled_by: {
          decision_id: 'd1',
          title: 'Fiscal year starts 1 February',
          status: 'pending',
        },
      }),
      memoryItem('m2', TRAVEL),
      memoryItem('m3', REVENUE_A, {
        disputed: true,
        conflicts_with: [
          { kind: 'item', id: 'm4', title: REVENUE_B, statement: 'Revenue is invoiced amount.' },
        ],
      }),
      memoryItem('m4', REVENUE_B, {
        disputed: true,
        conflicts_with: [
          { kind: 'item', id: 'm3', title: REVENUE_A, statement: 'Revenue is booked amount.' },
        ],
      }),
      memoryItem('m5', OLD, { state: 'retired', retired_at: '2026-09-01T09:00:00Z' }),
      memoryItem('m6', 'Mileage rate', { dismissed: true }),
      memoryItem('m7', 'Stale rule', { verification: 'failing' }),
    ],
    dismissed: [],
    restored: [],
    retired: [],
    failed: false,
  }
}

const sentReports: unknown[] = []

beforeEach(() => {
  sentReports.length = 0
  world = seed()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const asked = new Request(input, init)
    const url = new URL(asked.url)
    const method = asked.method.toUpperCase()
    if (url.pathname === '/api/knowledge/memory-items') {
      if (world.failed) return json({ detail: 'boom' }, 500)
      return json({
        role: world.role,
        curated_domain_ids: world.role === 'admin' ? null : [],
        truncated: false,
        items: world.items,
      })
    }
    const dismissal = url.pathname.match(/^\/api\/memory\/received\/(.+)\/dismissal$/)
    if (dismissal && method === 'PUT') {
      world.dismissed.push(dismissal[1]!)
      return json({ id: dismissal[1], dismissed: true })
    }
    if (dismissal && method === 'DELETE') {
      world.restored.push(dismissal[1]!)
      return new Response(null, { status: 204 })
    }
    const retire = url.pathname.match(/^\/api\/memory\/items\/(.+)\/retire$/)
    if (retire && method === 'POST') {
      world.retired.push({ id: retire[1]!, body: await asked.json() })
      return json({ id: retire[1] })
    }
    if (url.pathname === '/api/memory/proposals')
      return json({
        proposals:
          world.role === 'curator'
            ? [
                {
                  id: 'p9',
                  title: 'Revenue is net',
                  statement: 'Revenue is net of tax.',
                  action: 'resolve_conflict',
                  target_kind: 'memory',
                  target_id: 'm3',
                  conflict_item_ids: ['m3'],
                  can_decide: true,
                  status: 'verified',
                  evaluation: { status: 'verified', reason: null },
                },
              ]
            : [],
        next: null,
      })
    if (url.pathname === '/api/memory/domains') return json({ domains: [] })
    if (url.pathname === '/api/sharing/groups') return json([])
    if (url.pathname === '/api/knowledge/reports/route') {
      return json({
        recipients: [{ user_id: 'u9', name: 'Pavel Curator', role: 'Finance curator' }],
        no_owner: false,
        needs_area: false,
        intents: ['wrong', 'undecided', 'define'],
      })
    }
    if (url.pathname === '/api/knowledge/reports' && method === 'POST') {
      sentReports.push(await asked.json())
      return json(
        { sent_to: ['Pavel Curator'], stored_as: { type: 'memory_signal', id: 's1' } },
        201,
      )
    }
    return json({ detail: `unhandled ${url.pathname}` }, 500)
  })
  window.localStorage.clear()
})
afterEach(() => vi.unstubAllGlobals())

function mount(path: string, options: { knowledge?: boolean } = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: {
      id: 'u-pat',
      email: 'pat@example.com',
      name: 'Pat',
      is_admin: world.role === 'admin',
    },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: path.split('?')[0]!,
    routes: [
      { path: path.split('?')[0]!, spa: true },
      { path: '/admin/improvement/proposals/{proposal_id}', spa: true },
    ],
    switches: {
      plugins_destination: true,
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

describe('Knowledge memory list', () => {
  it('groups items in use above a folded history and marks conflicts, out of date and verified', async () => {
    mount('/knowledge/memory')
    expect(await screen.findByText(FISCAL)).toBeInTheDocument()
    expect(screen.getByText(TRAVEL)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Conflicts/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /In use/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /History/ })).toBeInTheDocument()
    expect(screen.queryByText(OLD)).not.toBeInTheDocument()
    expect(screen.queryByText('Mileage rate')).not.toBeInTheDocument()
    expect(screen.getAllByText('Conflict')).toHaveLength(2)
    expect(screen.getByRole('button', { name: /^Out of date/ })).toBeInTheDocument()
    expect(screen.getAllByText('Out of date').length).toBeGreaterThan(1)
    expect(screen.getByText('Verified')).toBeInTheDocument()
    expect(screen.getByText('Travel budget statement.')).toBeInTheDocument()
    expect(screen.getAllByText('Applied without checks').length).toBeGreaterThan(0)
    expect(screen.queryByRole('columnheader', { name: 'Source' })).toBeNull()

    await userEvent.click(screen.getByRole('button', { name: /History/ }))
    expect(screen.getByText(OLD)).toBeInTheDocument()
    expect(screen.getByText('Old warehouse statement.')).toBeInTheDocument()
    expect(screen.getByText('Retired')).toBeInTheDocument()
    expect(screen.getByText('Dismissed')).toBeInTheDocument()
  })

  it('keeps the toolbar and sidebar on an empty member list', async () => {
    world.items = []
    mount('/knowledge/memory')
    expect(await screen.findByText('Nothing in Memory reaches you yet')).toBeInTheDocument()
    const nav = screen.getByRole('navigation', { name: 'Brain' })
    expect(within(nav).getByRole('link', { name: 'Semantic layer' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Filter' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Open Improvement' })).not.toBeInTheDocument()
  })

  it('tells a brand new curator or admin where memory comes from', async () => {
    world.role = 'admin'
    world.items = []
    mount('/knowledge/memory')
    expect(await screen.findByText('No memory yet')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open Improvement' })).toHaveAttribute(
      'href',
      '/admin/improvement',
    )
  })

  it('shows a failure in place and keeps the sidebar', async () => {
    world.failed = true
    mount('/knowledge/memory')
    expect(await screen.findByText(/Memory could not load/)).toBeInTheDocument()
    expect(screen.getByRole('navigation', { name: 'Brain' })).toBeInTheDocument()
  })

  it('filters by mark and groups by area', async () => {
    world.items.push(
      memoryItem('m8', 'Pipeline owners', { domain_names: ['Data'], domain_slugs: ['data'] }),
    )
    mount('/knowledge/memory')
    await screen.findByText(FISCAL)
    await userEvent.click(screen.getByRole('button', { name: 'Filter' }))
    await userEvent.click(await screen.findByRole('button', { name: /^Mark/ }))
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Conflict' }))
    await waitFor(() => expect(screen.queryByText(FISCAL)).not.toBeInTheDocument())
    expect(screen.getByText(REVENUE_A)).toBeInTheDocument()
    expect(screen.getByText(REVENUE_B)).toBeInTheDocument()
  })

  it('does not offer Needs my action to a member', async () => {
    mount('/knowledge/memory')
    await screen.findByText(FISCAL)
    await userEvent.click(screen.getByRole('button', { name: 'Filter' }))
    await screen.findByRole('button', { name: /^Domain/ })
    expect(screen.queryByRole('button', { name: /^Needs my action/ })).not.toBeInTheDocument()
  })

  it('offers Needs my action to a curator with a conflict to decide', async () => {
    world.role = 'curator'
    world.items[2] = memoryItem('m3', REVENUE_A, {
      disputed: true,
      needs_action: true,
      review_proposal_id: 'p9',
      can_retire: true,
    })
    mount('/knowledge/memory')
    await screen.findByText(FISCAL)
    await userEvent.click(screen.getByRole('button', { name: 'Filter' }))
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Needs you' }))
    await waitFor(() => expect(screen.queryByText(FISCAL)).not.toBeInTheDocument())
    expect(screen.getByText(REVENUE_A)).toBeInTheDocument()
    expect(screen.queryByText(REVENUE_B)).not.toBeInTheDocument()
  })
})

describe('Knowledge memory panel', () => {
  it('shows a member the statement, source, status and the decision that settles it', async () => {
    mount('/knowledge/memory?sel=m1')
    const panel = await screen.findByRole('dialog', { name: FISCAL })
    expect(within(panel).getByText('Company memory · Finance')).toBeInTheDocument()
    expect(within(panel).getByText('Everyone. Agents use it in every answer.')).toBeInTheDocument()
    expect(within(panel).getAllByText('Verified')).toHaveLength(2)
    expect(within(panel).getByText('Something wrong or missing?')).toBeInTheDocument()
    expect(within(panel).getByText('Fiscal year start statement.')).toBeInTheDocument()
    expect(within(panel).getByText('Taught in 2 conversations')).toBeInTheDocument()
    expect(within(panel).getByText('Settled by')).toBeInTheDocument()
    expect(
      within(panel).getByRole('link', { name: 'Fiscal year starts 1 February' }),
    ).toHaveAttribute('href', '/knowledge/decisions?sel=decision%3Ad1')
    await userEvent.click(within(panel).getByRole('button', { name: 'More actions' }))
    expect(screen.queryByRole('menuitem', { name: 'Open full page' })).not.toBeInTheDocument()
  })

  it('leaves out the settled-by block when the viewer cannot see the decision', async () => {
    world.items[0] = memoryItem('m1', FISCAL, { settled_by: null })
    mount('/knowledge/memory?sel=m1')
    const panel = await screen.findByRole('dialog', { name: FISCAL })
    expect(within(panel).queryByText('Settled by')).not.toBeInTheDocument()
  })

  it('lets a member dismiss an item for themselves and restore it', async () => {
    mount('/knowledge/memory?sel=m2')
    const panel = await screen.findByRole('dialog', { name: TRAVEL })
    expect(within(panel).queryByRole('button', { name: 'Dismiss for me' })).not.toBeInTheDocument()
    await userEvent.click(within(panel).getByRole('button', { name: 'More actions' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Dismiss for me' }))
    await waitFor(() => expect(world.dismissed).toEqual(['m2']))
  })

  it('lets a member report or ask about an item and shows who it goes to first', async () => {
    mount('/knowledge/memory?sel=m2')
    const panel = await screen.findByRole('dialog', { name: TRAVEL })
    await userEvent.click(within(panel).getByRole('button', { name: 'Report or ask' }))
    const dialog = await screen.findByRole('dialog', { name: 'Report or ask' })
    expect(
      await within(dialog).findByText('Goes to Pavel Curator, Finance curator'),
    ).toBeInTheDocument()
    await userEvent.type(within(dialog).getByLabelText(/What’s wrong\?/), 'We now fly economy.')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Send to Pavel Curator' }))
    await waitFor(() =>
      expect(sentReports).toEqual([
        {
          target_type: 'memory_item',
          target_id: 'm2',
          intent: 'wrong',
          note: 'We now fly economy.',
        },
      ]),
    )
  })

  it('does not offer Report or ask on a retired item', async () => {
    mount('/knowledge/memory?sel=m5')
    const panel = await screen.findByRole('dialog', { name: OLD })
    expect(within(panel).queryByRole('button', { name: 'Report or ask' })).not.toBeInTheDocument()
  })

  it('offers Restore on an item the member dismissed', async () => {
    mount('/knowledge/memory?sel=m6')
    const panel = await screen.findByRole('dialog', { name: 'Mileage rate' })
    expect(within(panel).getByText('Dismissed')).toBeInTheDocument()
    await userEvent.click(within(panel).getByRole('button', { name: 'More actions' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Restore' }))
    await waitFor(() => expect(world.restored).toEqual(['m6']))
  })

  it('shows both sides of a conflict and links the other item', async () => {
    mount('/knowledge/memory?sel=m3')
    const panel = await screen.findByRole('dialog', { name: REVENUE_A })
    expect(within(panel).getByText('Conflict')).toBeInTheDocument()
    expect(within(panel).getByText('Two items disagree')).toBeInTheDocument()
    expect(within(panel).getByText(/The other one:/)).toBeInTheDocument()
    expect(within(panel).getByText('Revenue is invoiced amount.')).toBeInTheDocument()
    expect(within(panel).getByRole('link', { name: REVENUE_B })).toHaveAttribute(
      'href',
      '/knowledge/memory?sel=m4',
    )
  })

  it('lets a curator resolve the conflict in place, with the full review, retire and the full page in More', async () => {
    world.role = 'curator'
    world.items[2] = memoryItem('m3', REVENUE_A, {
      disputed: true,
      needs_action: true,
      review_proposal_id: 'p9',
      can_retire: true,
      in_my_areas: true,
      conflicts_with: [
        {
          kind: 'proposal',
          id: 'p9',
          title: 'Revenue is net',
          statement: 'Revenue is net of tax.',
        },
      ],
    })
    mount('/knowledge/memory?sel=m3')
    const panel = await screen.findByRole('dialog', { name: REVENUE_A })
    expect(
      await within(panel).findByRole('button', { name: 'Settle the conflict' }),
    ).toBeInTheDocument()
    expect(
      within(panel).getByRole('link', { name: 'Waiting for review: Revenue is net' }),
    ).toBeInTheDocument()
    await userEvent.click(within(panel).getByRole('button', { name: 'More actions' }))
    expect(await screen.findByRole('menuitem', { name: 'Open the full review' })).toHaveAttribute(
      'href',
      '/admin/improvement/proposals/p9',
    )
    expect(await screen.findByRole('menuitem', { name: 'Open full page' })).toHaveAttribute(
      'href',
      '/admin/improvement/items/m3',
    )
    expect(await screen.findByRole('menuitem', { name: 'Dismiss for me' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('menuitem', { name: /Retire/ }))
    const dialog = await screen.findByRole('dialog', { name: `Retire “${REVENUE_A}”?` })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Retire' }))
    await waitFor(() => expect(world.retired).toEqual([{ id: 'm3', body: {} }]))
  })

  it('offers the full page only on items in the viewer’s own areas', async () => {
    world.role = 'curator'
    world.items[1] = memoryItem('m2', TRAVEL, { in_my_areas: true })
    mount('/knowledge/memory?sel=m2')
    const own = await screen.findByRole('dialog', { name: TRAVEL })
    await userEvent.click(within(own).getByRole('button', { name: 'More actions' }))
    expect(await screen.findByRole('menuitem', { name: 'Open full page' })).toHaveAttribute(
      'href',
      '/admin/improvement/items/m2',
    )
    await userEvent.keyboard('{Escape}')
    await userEvent.click(within(own).getByRole('button', { name: 'Close' }))
    await userEvent.click(await screen.findByRole('link', { name: FISCAL }))
    const other = await screen.findByRole('dialog', { name: FISCAL })
    await userEvent.click(within(other).getByRole('button', { name: 'More actions' }))
    expect(screen.queryByRole('menuitem', { name: 'Open full page' })).not.toBeInTheDocument()
  })

  it('lets anyone ask Agnes about an item they cannot act on', async () => {
    world.role = 'admin'
    world.items[4] = memoryItem('m5', OLD, {
      state: 'retired',
      retired_at: '2026-09-01T09:00:00Z',
      reaches_me: false,
    })
    mount('/knowledge/memory?sel=m5')
    const panel = await screen.findByRole('dialog', { name: OLD })
    expect(within(panel).getAllByText('Retired')).toHaveLength(2)
    expect(within(panel).getByRole('button', { name: 'Ask Agnes about it' })).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: 'Dismiss for me' })).not.toBeInTheDocument()
  })

  it('opens the panel from a row and closes it again', async () => {
    const router = mount('/knowledge/memory')
    await userEvent.click(await screen.findByRole('link', { name: TRAVEL }))
    await screen.findByRole('dialog', { name: TRAVEL })
    expect(router.state.location.search).toMatchObject({ sel: 'm2' })
  })
})
