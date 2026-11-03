import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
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

function decision(id: string, title: string, binding: boolean, status: string) {
  return {
    id,
    title,
    statement: `${title}.`,
    binding,
    status,
    can_confirm: false,
    can_manage: false,
    confirmed_at: null,
    decided_at: '2026-10-20T00:00:00Z',
    decided_by_name: 'Olga Petrova',
    decided_by_user_id: null,
    domain_id: null,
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
  }
}

const AGREED = 'Fiscal year starts 1 February'
const PENDING = 'Discounts above 20% need deal desk approval'
let noDecisions = false

beforeEach(() => {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(new Request(input, init).url)
    if (url.pathname === '/api/decisions')
      return json({
        items: noDecisions
          ? []
          : [decision('d1', AGREED, true, 'active'), decision('d2', PENDING, false, 'pending')],
        has_more: false,
        decision_domain_ids: [],
        decision_domains: [],
      })
    if (url.pathname === '/api/metrics')
      return json({
        metrics: [
          { id: 'revenue/arr', name: 'arr', display_name: 'Annual Recurring Revenue' },
          { id: 'revenue/mrr', name: 'mrr', display_name: 'Monthly Recurring Revenue' },
        ],
      })
    if (url.pathname === '/api/glossary')
      return json({ terms: [{ id: 'churn', term: 'Churn', definition: 'ARR lost.' }] })
    if (url.pathname === '/api/semantic-layer/overview')
      return json({ models: [{ slug: 'sales_reporting', name: 'Sales reporting' }] })
    return json({ detail: `unhandled ${url.pathname}` }, 500)
  })
  window.localStorage.clear()
  noDecisions = false
})
afterEach(() => vi.unstubAllGlobals())

function mount(path: string, switches: Partial<NonNullable<Bootstrap['switches']>> = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'person@example.com', name: 'Pat', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: path.split('?')[0]!,
    routes: [{ path: path.split('?')[0]!, spa: true }],
    switches: {
      plugins_destination: true,
      agents_inbox_next: false,
      knowledge: true,
      ...switches,
    },
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('Knowledge', () => {
  it('shows agreed decisions open and keeps in-progress ones folded', async () => {
    mount('/knowledge/decisions')
    expect(await screen.findByText(AGREED)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /In progress/ })).toBeInTheDocument()
    expect(screen.queryByText(PENDING)).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Record a decision' })).not.toBeInTheDocument()
  })

  it('groups definitions by kind, with semantic models, and reads the search from the address', async () => {
    mount('/knowledge/definitions?q=recurring')
    expect(await screen.findByText('Annual Recurring Revenue')).toBeInTheDocument()
    expect(screen.getByText('Monthly Recurring Revenue')).toBeInTheDocument()
    expect(screen.queryByText('Churn')).not.toBeInTheDocument()
    expect(screen.queryByText('Sales reporting')).not.toBeInTheDocument()
  })

  it('carries the search to the other tabs and offers them when nothing matches', async () => {
    mount('/knowledge/definitions?q=zzzz')
    expect(await screen.findByText('Nothing in Definitions matches “zzzz”.')).toBeInTheDocument()
    const views = screen.getByRole('navigation', { name: 'Views' })
    expect(within(views).getByRole('link', { name: /Decisions/ })).toHaveAttribute(
      'href',
      '/knowledge/decisions?q=zzzz',
    )
    expect(within(views).getByRole('link', { name: 'Memory' })).toHaveAttribute(
      'href',
      '/knowledge/memory?q=zzzz',
    )
  })

  it('counts matches on the other tabs and links only the tabs that have some', async () => {
    mount('/knowledge/definitions?q=zzzz')
    const views = await screen.findByRole('navigation', { name: 'Views' })
    await waitFor(() =>
      expect(within(views).getByRole('link', { name: /Decisions/ })).toHaveTextContent(/\d/),
    )
    expect(await screen.findByRole('link', { name: /^Decisions \(\d+\)$/ })).toBeInTheDocument()
  })

  it('lists semantic models as their own group', async () => {
    mount('/knowledge/definitions')
    expect(await screen.findByText('Sales reporting')).toBeInTheDocument()
    expect(screen.getAllByText('Model').length).toBeGreaterThan(0)
  })

  it('hides the Decisions tab where company decisions are unavailable', async () => {
    mount('/knowledge/definitions', { company_decisions: false })
    const views = await screen.findByRole('navigation', { name: 'Views' })
    expect(within(views).queryByRole('link', { name: /Decisions/ })).not.toBeInTheDocument()
    expect(within(views).getByRole('link', { name: /Memory/ })).toBeInTheDocument()
  })

  it('keeps the tab switch on an empty tab', async () => {
    noDecisions = true
    mount('/knowledge/decisions')
    expect(await screen.findByText('No decisions yet')).toBeInTheDocument()
    const views = screen.getByRole('navigation', { name: 'Views' })
    expect(within(views).getByRole('link', { name: /Definitions/ })).toBeInTheDocument()
  })
})
