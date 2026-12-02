import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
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

function navWith(can: Record<string, boolean>): NonNullable<Bootstrap['nav']> {
  return {
    home: '/dashboard',
    style: 'rail',
    brand: {
      name: 'Agnes',
      short: 'Agnes',
      instance: 'Acme',
      logo: null,
      logo_mark: null,
      orb: '',
    },
    user: {
      name: 'Pat',
      email: 'person@example.com',
      picture: null,
      admin: false,
      admin_paused: false,
    },
    can: { knowledge_enabled: true, ...can },
    bell: { needs_you: 0, needs_you_new: false, updates_unread: false, label: 'Inbox' },
    agent_attention: 0,
    logout: '/auth/logout',
    admin: null,
  }
}

function mount(
  path: string,
  switches: Partial<NonNullable<Bootstrap['switches']>> = {},
  nav?: Bootstrap['nav'],
) {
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
      knowledge: true,
      ...switches,
    },
    ...(nav ? { nav } : {}),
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

  it('runs a digits-only search typed into the address on the all-knowledge page', async () => {
    mount('/knowledge/all?q=2025')
    expect(await screen.findByRole('searchbox', { name: 'Search everything' })).toHaveValue('2025')
    expect(screen.queryByText('Something went wrong!')).not.toBeInTheDocument()
  })

  it('runs a digits-only search typed into the address on a tab page', async () => {
    mount('/knowledge/definitions?q=2025')
    expect(await screen.findByRole('searchbox', { name: 'Search definitions' })).toHaveValue('2025')
    const nothing = await waitFor(() => {
      const state = document.querySelector('[data-state-kind]:not([data-state-kind="loading"])')
      expect(state).not.toBeNull()
      return state as HTMLElement
    })
    expect(screen.queryByText('Annual Recurring Revenue')).not.toBeInTheDocument()
    fireEvent.click(within(nothing).getByRole('button', { name: 'Clear search' }))
    expect(await screen.findByText('Annual Recurring Revenue')).toBeInTheDocument()
  })

  it('shows the Brain sidebar without Home or Semantic models', async () => {
    mount('/knowledge/definitions')
    const nav = await screen.findByRole('navigation', { name: 'Brain' })
    expect(within(nav).getByRole('link', { name: 'Semantic layer' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(within(nav).getByRole('link', { name: 'Certified queries' })).toHaveAttribute(
      'href',
      '/knowledge/definitions?kind=Certified%20query',
    )
    expect(within(nav).queryByRole('link', { name: 'Semantic models' })).not.toBeInTheDocument()
    expect(within(nav).queryByRole('link', { name: 'Home' })).not.toBeInTheDocument()
    expect(within(nav).getByRole('link', { name: 'Data packages' })).toHaveAttribute(
      'href',
      '/library?view=data',
    )
  })

  it('lists semantic models on their own page, not among definitions', async () => {
    mount('/knowledge/definitions?kind=Model')
    expect(await screen.findByText('Sales reporting')).toBeInTheDocument()
    expect(screen.queryByText('Clear all')).not.toBeInTheDocument()
    expect(screen.getAllByText('Model').length).toBeGreaterThan(0)
  })

  it('lists data and documents with the other types and subjects as plain links', async () => {
    mount('/knowledge/definitions')
    const nav = await screen.findByRole('navigation', { name: 'Brain' })
    expect(within(nav).getByRole('link', { name: 'Documents' })).toHaveAttribute(
      'href',
      '/library?view=files',
    )
    expect(within(nav).queryByRole('link', { name: 'All knowledge' })).not.toBeInTheDocument()
    expect(within(nav).queryByRole('button', { name: /Expand/ })).not.toBeInTheDocument()
    expect(within(nav).queryByRole('searchbox')).not.toBeInTheDocument()
  })

  it('hides Decisions in the sidebar where company decisions are unavailable', async () => {
    mount('/knowledge/definitions', { company_decisions: false })
    const nav = await screen.findByRole('navigation', { name: 'Brain' })
    expect(within(nav).queryByRole('link', { name: 'Decisions' })).not.toBeInTheDocument()
    expect(within(nav).getByRole('link', { name: 'Company memory' })).toBeInTheDocument()
  })

  it('titles the page after the type the sidebar opened', async () => {
    mount('/knowledge/definitions?kind=Model')
    expect(await screen.findByRole('heading', { name: 'Semantic models' })).toBeInTheDocument()
  })

  it.each([false, true])(
    'keeps every Brain part, the Map included, in the side menu (brain pages %s)',
    async (brainPages) => {
      mount('/knowledge/definitions', {}, navWith({ brain_pages: brainPages }))
      const nav = await screen.findByRole('navigation', { name: 'Brain' })
      for (const [name, href] of [
        ['Needs review', '/knowledge/review'],
        ['Map', '/knowledge/map'],
        ['Semantic layer', '/knowledge/definitions'],
        ['Company memory', '/knowledge/memory'],
      ])
        expect(within(nav).getByRole('link', { name })).toHaveAttribute('href', href)
      const pages = within(nav).queryByRole('link', { name: 'Brain pages' })
      if (brainPages) expect(pages).toHaveAttribute('href', '/artifacts?origin=brain')
      else expect(pages).not.toBeInTheDocument()
    },
  )

  it('keeps the sidebar on an empty list', async () => {
    noDecisions = true
    mount('/knowledge/decisions')
    expect(await screen.findByText('No decisions yet')).toBeInTheDocument()
    const nav = screen.getByRole('navigation', { name: 'Brain' })
    expect(within(nav).getByRole('link', { name: 'Semantic layer' })).toBeInTheDocument()
  })
})
