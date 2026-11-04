import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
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

function decision(id: string, title: string, settles: { id: string; title: string }[] = []) {
  return {
    id,
    title,
    statement: `${title}. Q1 is February to April.`,
    binding: true,
    status: 'active',
    can_confirm: false,
    can_manage: false,
    confirmed_at: null,
    decided_at: '2026-10-20T00:00:00Z',
    decided_by_name: 'Olga Petrova',
    decided_by_user_id: null,
    domain_id: 'md_finance',
    domain_name: 'Finance',
    question_key: null,
    rationale: null,
    reaffirmed_at: null,
    reaffirmed_by: null,
    recorded_at: '2026-10-20T00:00:00Z',
    recorded_by: null,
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
    settles,
    settles_count: settles.length,
  }
}

function memory(id: string, title: string, over: Record<string, unknown> = {}) {
  return {
    id,
    title,
    statement: `${title}.`,
    state: 'active',
    verification: 'unverified',
    checked_at: null,
    disputed: false,
    dismissed: false,
    reaches_me: true,
    domain_ids: ['md_finance'],
    domain_names: ['Finance'],
    domain_slugs: ['finance'],
    scope: 'all',
    evidence_count: 0,
    updated_at: '2026-10-20T00:00:00Z',
    retired_at: null,
    conflicts_with: [],
    settled_by: null,
    review_proposal_id: null,
    needs_action: false,
    can_retire: false,
    in_my_areas: true,
    ...over,
  }
}

let canRetire = false

beforeEach(() => {
  canRetire = false
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(new Request(input, init).url)
    if (url.pathname === '/api/decisions')
      return json({
        items: [
          decision('d1', 'Fiscal year starts 1 February', [
            { id: 'm1', title: 'Fiscal year follows the calendar year' },
          ]),
        ],
        has_more: false,
        decision_domain_ids: [],
        decision_domains: [],
      })
    if (url.pathname === '/api/knowledge/memory-items')
      return json({
        role: canRetire ? 'curator' : 'member',
        curated_domain_ids: null,
        truncated: false,
        items: [
          memory('m1', 'Fiscal year follows the calendar year', {
            can_retire: canRetire,
            settled_by: {
              decision_id: 'd1',
              title: 'Fiscal year starts 1 February',
              status: 'pending',
            },
          }),
          memory('m2', 'ARR is reported at plan FX rates'),
        ],
      })
    if (url.pathname === '/api/metrics')
      return json({
        metrics: [
          {
            id: 'revenue/arr',
            name: 'arr',
            display_name: 'Annual Recurring Revenue',
            description: 'MRR annualized.',
            synonyms: ['ARR'],
          },
        ],
      })
    if (url.pathname === '/api/glossary') return json({ terms: [] })
    if (url.pathname === '/api/semantic-layer/overview') return json({ models: [] })
    if (url.pathname === '/api/knowledge/definition-usage') return json({ usage: {} })
    if (url.pathname === '/api/knowledge/topics')
      return json({
        topics: [
          {
            id: 'fiscal-year',
            name: 'Fiscal year',
            area: 'Finance',
            family: false,
            related: [],
            definitions: [],
            answers: [],
            decisions: ['d1'],
            memory: ['m1'],
          },
          {
            id: 'annual-recurring-revenue',
            name: 'Annual Recurring Revenue',
            area: 'Finance',
            family: false,
            related: ['fiscal-year'],
            definitions: ['def:metric:revenue/arr'],
            answers: [],
            decisions: [],
            memory: ['m2'],
          },
        ],
      })
    return json({ detail: `unhandled ${url.pathname}` }, 500)
  })
  window.localStorage.clear()
})
afterEach(() => vi.unstubAllGlobals())

function mount(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'person@example.com', name: 'Pat', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: path.split('?')[0]!,
    routes: [{ path: path.split('?')[0]!, spa: true }],
    switches: { plugins_destination: true, agents_inbox_next: false, knowledge: true },
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

describe('Knowledge home', () => {
  it('leads with search, explains topics and shows where to start', async () => {
    mount('/knowledge')
    expect(await screen.findByRole('heading', { name: 'Knowledge' })).toBeInTheDocument()
    expect(screen.getByLabelText('Search Knowledge')).toBeInTheDocument()
    expect(screen.getByText(/A topic is one page per business idea/)).toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: 'Start here' })).toBeInTheDocument()
    const arr = await screen.findAllByRole('link', { name: /Annual Recurring Revenue/ })
    expect(
      arr.some((a) => a.getAttribute('href') === '/knowledge/topics/annual-recurring-revenue'),
    ).toBe(true)
    expect(screen.getByRole('link', { name: 'All 2 topics' })).toHaveAttribute(
      'href',
      '/knowledge/topics',
    )
    const nav = screen.getByRole('navigation', { name: 'Knowledge' })
    expect(within(nav).getByRole('link', { name: 'Home' })).toHaveAttribute('aria-current', 'page')
  })

  it('points a curator to what needs review', async () => {
    canRetire = true
    mount('/knowledge')
    expect(await screen.findByRole('link', { name: /1 item needs you/ })).toHaveAttribute(
      'href',
      '/knowledge/review',
    )
  })

  it('searches inside topics and points to Browse everything', async () => {
    mount('/knowledge')
    await screen.findAllByRole('link', { name: /Annual Recurring Revenue/ })
    await userEvent.type(screen.getByLabelText('Search Knowledge'), 'plan FX')
    expect(await screen.findByRole('heading', { name: 'Topics' })).toBeInTheDocument()
    const browse = screen.getAllByRole('link', { name: 'Browse everything' })
    expect(browse.some((a) => a.getAttribute('href') === '/knowledge/all?q=plan%20FX')).toBe(true)
  })

  it('pins the topic and what agents use above other results on a strong match', async () => {
    mount('/knowledge')
    await screen.findAllByRole('link', { name: /Annual Recurring Revenue/ })
    await userEvent.type(screen.getByLabelText('Search Knowledge'), 'fiscal')
    const pinned = await screen.findByRole('link', { name: /Open the topic/ })
    expect(pinned).toHaveAttribute('href', '/knowledge/topics/fiscal-year')
    expect(pinned).toHaveTextContent('What agents use')
  })
})

describe('Needs review', () => {
  it('lists what a curator can settle', async () => {
    canRetire = true
    mount('/knowledge/review')
    expect(
      await screen.findByRole('link', { name: /Fiscal year: a learned rule is out of date/ }),
    ).toHaveAttribute('href', '/knowledge/topics/fiscal-year')
    expect(screen.getByRole('heading', { name: 'Conflicts and out of date' })).toBeInTheDocument()
  })

  it('says so when nothing needs a member', async () => {
    mount('/knowledge/review')
    expect(await screen.findByText(/Nothing needs you/)).toBeInTheDocument()
  })
})

describe('Subject page', () => {
  it('lists the topics in one subject', async () => {
    mount('/knowledge/subjects/finance')
    expect(await screen.findByRole('heading', { name: 'Finance' })).toBeInTheDocument()
    const table = await screen.findByRole('table')
    expect(await within(table).findByText('Fiscal year')).toBeInTheDocument()
  })
})

describe('Topic page', () => {
  it('says what agents use and shows the disagreement without a settle action for a member', async () => {
    mount('/knowledge/topics/fiscal-year')
    expect(await screen.findByRole('heading', { name: 'Fiscal year' })).toBeInTheDocument()
    expect(
      screen.getAllByRole('link', { name: 'Fiscal year starts 1 February' })[0],
    ).toHaveAttribute('href', expect.stringContaining('sel=decision'))
    expect(screen.getByRole('heading', { name: 'Out of date' })).toBeInTheDocument()
    expect(screen.getAllByText(/Out of date/).length).toBeGreaterThan(0)
    expect(screen.getByText(/the agreed decision has replaced/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Retire/ })).toBeNull()
  })

  it('lets a curator settle it', async () => {
    canRetire = true
    mount('/knowledge/topics/fiscal-year')
    expect(await screen.findByRole('button', { name: 'Retire it' })).toBeInTheDocument()
    expect(screen.getByText(/You can settle this/)).toBeInTheDocument()
  })

  it('opens an item in a side panel and keeps you on the topic', async () => {
    const router = mount('/knowledge/topics/annual-recurring-revenue')
    await screen.findByRole('heading', { name: 'Annual Recurring Revenue' })
    await userEvent.click(screen.getByRole('link', { name: /ARR is reported at plan FX rates/ }))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/knowledge/topics/annual-recurring-revenue')
    expect(router.state.location.search).toMatchObject({ sel: 'memory:m2' })
  })
})

describe('All topics', () => {
  it('lists every topic with the Knowledge sidebar', async () => {
    mount('/knowledge/topics')
    expect(await screen.findByText('Annual Recurring Revenue')).toBeInTheDocument()
    expect(screen.getByText('Fiscal year')).toBeInTheDocument()
    expect(screen.getByRole('navigation', { name: 'Knowledge' })).toBeInTheDocument()
  })
})
