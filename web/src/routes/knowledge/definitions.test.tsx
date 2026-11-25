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

const PETRA = { user_id: 'u-petra', email: 'petra@example.com', name: 'Petra Novak' }

const METRICS = [
  {
    id: 'revenue/arr',
    name: 'arr',
    display_name: 'Annual Recurring Revenue',
    description: 'Yearly value of active subscriptions.',
    category: 'revenue',
    synonyms: ['yearly revenue'],
    expression: 'SUM(subscription_value)',
    approval: {
      state: 'approved',
      approved_at: '2026-10-03T09:00:00Z',
      approved_by: 'u-petra',
      approved_by_email: 'petra@example.com',
      owner: PETRA,
    },
  },
  {
    id: 'revenue/mrr',
    name: 'mrr',
    display_name: 'Monthly Recurring Revenue',
    description: 'Monthly value of active subscriptions.',
    category: 'revenue',
    approval: {
      state: 'draft',
      owner: { user_id: 'u-olga', email: 'olga@example.com', name: 'Olga Petrova' },
    },
  },
  {
    id: 'revenue/nrr',
    name: 'nrr',
    display_name: 'Net Revenue Retention',
    approval: { state: 'lapsed', owner: PETRA },
  },
]

const QUERIES = [
  {
    id: 'q1',
    slug: 'arr-by-country',
    title: 'ARR by country',
    question: 'Which countries bring in the most ARR?',
    metric_id: 'revenue/arr',
    owner: PETRA,
    certification: {
      state: 'certified',
      certified_by: 'u-petra',
      certified_at: '2026-10-05T09:00:00Z',
    },
  },
]

const TERMS = [
  { id: 'churn', term: 'Churn', definition: 'Customers who left.' },
  { id: 'arr', term: 'ARR', definition: 'Annual recurring revenue, as finance counts it.' },
]

beforeEach(() => {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(new Request(input, init).url)
    if (url.pathname === '/api/metrics')
      return json({ metrics: METRICS.map(({ expression: _expression, ...metric }) => metric) })
    if (url.pathname.startsWith('/api/metrics/')) {
      const id = decodeURIComponent(url.pathname.slice('/api/metrics/'.length))
      const metric = METRICS.find((row) => row.id === id)
      return metric ? json(metric) : json({ detail: 'not found' }, 404)
    }
    if (url.pathname === '/api/glossary') return json({ terms: TERMS })
    if (url.pathname === '/api/certified-queries') return json({ data: QUERIES })
    if (url.pathname === '/api/certified-queries/q1')
      return json({ ...QUERIES[0], sql: 'SELECT 1' })
    if (url.pathname === '/api/semantic-layer/overview')
      return json({
        models: [{ id: 'm1', slug: 'sales_reporting', name: 'Sales reporting' }],
        metrics: [{ id: 'revenue/arr', facet_model: 'sales_reporting' }],
      })
    if (url.pathname === '/api/knowledge/definition-usage')
      return json({
        usage: { 'def:metric:revenue/arr': [{ slug: 'revenue-core', name: 'Revenue Core' }] },
      })
    return json({ detail: `unhandled ${url.pathname}` }, 500)
  })
  window.localStorage.clear()
})
afterEach(() => vi.unstubAllGlobals())

function mount(path: string, user: Partial<Bootstrap['user']> = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: {
      id: 'u-petra',
      email: 'petra@example.com',
      name: 'Petra Novak',
      is_admin: false,
      ...user,
    },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: path.split('?')[0]!,
    routes: [{ path: path.split('?')[0]!, spa: true }],
    switches: {
      plugins_destination: true,
      agents_inbox_next: false,
      knowledge: true,
      metric_governance: true,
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

describe('Knowledge definitions', () => {
  it('opens a definition in the side panel from its row', async () => {
    const router = mount('/knowledge/definitions')
    await userEvent.click(await screen.findByRole('link', { name: 'Annual Recurring Revenue' }))
    await waitFor(() =>
      expect(router.state.location.search).toMatchObject({ sel: 'def:metric:revenue/arr' }),
    )
    expect(router.state.location.pathname).toBe('/knowledge/definitions')
    const panel = await screen.findByRole('dialog', {
      name: /Annual Recurring Revenue|Monthly Recurring Revenue/,
    })
    expect(within(panel).getByText('Metric · Revenue')).toBeInTheDocument()
    expect(within(panel).getAllByText('Agreed').length).toBeGreaterThan(0)
    expect(within(panel).getByText('Approved by')).toBeInTheDocument()
    expect(within(panel).getByText(/^Petra Novak,/)).toBeInTheDocument()
    expect(within(panel).getByText('Yearly value of active subscriptions.')).toBeInTheDocument()
    expect(within(panel).getByText('Also called')).toBeInTheDocument()
    expect(within(panel).getByText(/yearly revenue/)).toBeInTheDocument()
    expect(await within(panel).findByText('SUM(subscription_value)')).toBeInTheDocument()
    const modelLinks = within(panel).getAllByRole('link', { name: 'Sales reporting' })
    expect(modelLinks).toHaveLength(1)
    modelLinks.forEach((link) =>
      expect(link).toHaveAttribute('href', '/semantic-layer/sales_reporting'),
    )
    expect(within(panel).getByText('ARR by country')).toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Run in chat' })).toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Ask Agnes about it' })).toBeInTheDocument()
    expect(within(panel).getByText('Something wrong or missing?')).toBeInTheDocument()
    await userEvent.click(within(panel).getByRole('button', { name: 'Report or ask' }))
    expect(await screen.findByRole('dialog', { name: 'Report or ask' })).toHaveTextContent(
      /About (Annual|Monthly) Recurring Revenue/,
    )
    await userEvent.keyboard('{Escape}')
    await userEvent.click(within(panel).getByRole('button', { name: 'More actions' }))
    expect(await screen.findByRole('menuitem', { name: 'Open full page' })).toHaveAttribute(
      'href',
      '/knowledge/definitions/metric/revenue/arr',
    )
  })

  it('opens the panel straight from the address, and says plainly when nothing was reviewed', async () => {
    mount('/knowledge/definitions?sel=def:metric:revenue/mrr')
    const panel = await screen.findByRole('dialog', {
      name: /Annual Recurring Revenue|Monthly Recurring Revenue/,
    })
    expect(within(panel).getByText('Not reviewed')).toBeInTheDocument()
    expect(within(panel).getByText('Owner')).toBeInTheDocument()
    expect(within(panel).getByText('Olga Petrova')).toBeInTheDocument()
  })

  it('folds a glossary term into the metric it names', async () => {
    mount('/knowledge/definitions?sel=def:term:arr')
    const panel = await screen.findByRole('dialog', {
      name: /Annual Recurring Revenue|Monthly Recurring Revenue/,
    })
    expect(
      within(panel).getByText('Annual recurring revenue, as finance counts it.'),
    ).toBeInTheDocument()
    expect(screen.getByText('Churn')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'ARR' })).not.toBeInTheDocument()
  })

  it('shows a status on every row, including Not reviewed', async () => {
    mount('/knowledge/definitions')
    await screen.findByText('Annual Recurring Revenue')
    expect(screen.getAllByText('Agreed').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Not reviewed').length).toBeGreaterThan(0)
    expect(screen.getByRole('columnheader', { name: 'Kind' })).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'Owner' })).toBeInTheDocument()
    expect(screen.getAllByText(/Out of date|Waiting on you/).length).toBeGreaterThan(0)
    expect(screen.queryByText('Lapsed')).not.toBeInTheDocument()
    expect(screen.queryByText('Approved')).not.toBeInTheDocument()
  })

  it('shows the full page for a definition, with a way back and the Knowledge sidebar', async () => {
    mount('/knowledge/definitions/metric/revenue/arr')
    expect(await screen.findByText('Approved by')).toBeInTheDocument()
    expect(screen.getByText(/^Petra Novak,/)).toBeInTheDocument()
    const nav = screen.getByRole('navigation', { name: 'Brain' })
    expect(within(nav).getByRole('link', { name: 'Definitions' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    const back = screen
      .getAllByRole('link', { name: /Definitions/ })
      .filter((a) => !nav.contains(a))
    expect(back[0]).toHaveAttribute('href', '/knowledge/definitions')
    expect(screen.getByRole('button', { name: 'Report or ask' })).toBeInTheDocument()
  })

  it('reaches a folded term at its own address', async () => {
    mount('/knowledge/definitions/term/arr')
    expect(
      await screen.findByText('Annual recurring revenue, as finance counts it.'),
    ).toBeInTheDocument()
  })

  it('says a definition is missing when its address matches none', async () => {
    mount('/knowledge/definitions/metric/nothing/here')
    expect(await screen.findByText(/doesn’t exist or you don’t have access/)).toBeInTheDocument()
  })
})
