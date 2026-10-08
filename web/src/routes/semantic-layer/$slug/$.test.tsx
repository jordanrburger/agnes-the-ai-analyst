import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const pathname = decodeURIComponent(new URL(req.url).pathname)
    const handler = handlers.get(`${req.method} ${pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const settle = () => act(async () => void (await new Promise((r) => setTimeout(r, 0))))

const DATASET_OBJECT = {
  slug: 'acme',
  model_name: 'Acme Model',
  is_imported: false,
  source_label: 'Native',
  source_ref: null,
  sync_mode: 'synced',
  object_type: 'dataset',
  object_type_label: 'Dataset',
  back_tab: 'datasets',
  object_name: 'orders',
  description: 'Order line items.',
  registry_href: null,
  ai: {
    instructions: 'Use for revenue questions.',
    examples: ['show orders by month'],
    keywords: ['orders'],
    synonyms: [],
    anti_keywords: [],
    hints: [],
    warnings: [],
  },
  dataset: {
    source: 'raw.orders',
    fields: [
      { name: 'id', datatype: 'BIGINT', role: 'Primary key', description: 'Row id' },
      { name: 'created_at', datatype: 'TIMESTAMP', role: 'Time dimension', description: 'Created' },
    ],
  },
  metric: null,
  relationship: null,
  constraint: null,
  glossary: null,
}

const METRIC_OBJECT = {
  slug: 'acme',
  model_name: 'Acme Model',
  is_imported: true,
  source_label: 'dbt',
  source_ref: 'models/metrics.yml',
  sync_mode: 'detached',
  object_type: 'metric',
  object_type_label: 'Metric',
  back_tab: 'metrics',
  object_name: 'revenue',
  description: null,
  registry_href: '/admin/semantic-layer/metrics/revenue',
  ai: null,
  dataset: null,
  metric: { expressions: [{ dialect: 'duckdb', expression: 'SUM(amount)' }] },
  relationship: null,
  constraint: null,
  glossary: null,
}

const RELATIONSHIP_OBJECT = {
  slug: 'acme',
  model_name: 'Acme Model',
  is_imported: false,
  source_label: 'Native',
  source_ref: null,
  sync_mode: 'synced',
  object_type: 'relationship',
  object_type_label: 'Relationship',
  back_tab: 'relationships',
  object_name: 'orders_to_customers',
  description: null,
  registry_href: null,
  ai: null,
  dataset: null,
  metric: null,
  relationship: {
    from_name: 'orders',
    to_name: 'customers',
    from_linked: true,
    to_linked: false,
    from_columns: ['customer_id'],
    to_columns: ['id'],
  },
  constraint: null,
  glossary: null,
}

const CONSTRAINT_OBJECT = {
  slug: 'acme',
  model_name: 'Acme Model',
  is_imported: false,
  source_label: 'Native',
  source_ref: null,
  sync_mode: 'synced',
  object_type: 'constraint',
  object_type_label: 'Constraint',
  back_tab: 'constraints',
  object_name: 'orders_must_have_customer',
  description: null,
  registry_href: null,
  ai: null,
  dataset: null,
  metric: null,
  relationship: null,
  constraint: {
    severity: 'error',
    rule: 'customer_id IS NOT NULL',
    metrics: ['revenue'],
    constraint_type: 'required_filter',
  },
  glossary: null,
}

const GLOSSARY_OBJECT = {
  slug: 'acme',
  model_name: 'Acme Model',
  is_imported: false,
  source_label: 'Native',
  source_ref: null,
  sync_mode: 'synced',
  object_type: 'glossary',
  object_type_label: 'Glossary term',
  back_tab: 'glossary',
  object_name: 'MRR',
  description: null,
  registry_href: null,
  ai: null,
  dataset: null,
  metric: null,
  relationship: null,
  constraint: null,
  glossary: { definition: 'Monthly recurring revenue.', see_also: ['ARR'] },
}

function mount({
  path = '/semantic-layer/acme/dataset:orders',
  isAdmin = false,
  handler,
}: {
  path?: string
  isAdmin?: boolean
  handler?: Handler
} = {}) {
  handlers.set(
    'GET /api/semantic-models/acme/objects/dataset:orders',
    handler ?? (() => json(DATASET_OBJECT)),
  )
  if (handler) {
    for (const objectId of [
      'metric:revenue',
      'relationship:orders_to_customers',
      'constraint:orders_must_have_customer',
      'glossary:MRR',
    ]) {
      handlers.set(`GET /api/semantic-models/acme/objects/${objectId}`, handler)
    }
  } else {
    handlers.set('GET /api/semantic-models/acme/objects/metric:revenue', () => json(METRIC_OBJECT))
    handlers.set('GET /api/semantic-models/acme/objects/relationship:orders_to_customers', () =>
      json(RELATIONSHIP_OBJECT),
    )
    handlers.set('GET /api/semantic-models/acme/objects/constraint:orders_must_have_customer', () =>
      json(CONSTRAINT_OBJECT),
    )
    handlers.set('GET /api/semantic-models/acme/objects/glossary:MRR', () => json(GLOSSARY_OBJECT))
  }
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: isAdmin },
    csrf_token: 'csrf-test',
    instance: { name: 'Agnes', brand: 'Agnes' },
    route: path,
    routes: [{ path: '/semantic-layer/{slug}/$', spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('SemanticObjectDetailRoute', () => {
  it('shows a loading state before the request settles', async () => {
    let resolve: (() => void) | undefined
    mount({
      handler: () =>
        new Promise((r) => {
          resolve = () => r(json(DATASET_OBJECT))
        }),
    })
    expect(await screen.findByText('Loading…')).toBeTruthy()
    resolve?.()
    await settle()
  })

  it('renders a dataset object with its fields table and source table', async () => {
    mount()
    expect(await screen.findByRole('heading', { level: 1, name: 'orders' })).toBeTruthy()
    expect(screen.getByText('Dataset')).toBeTruthy()
    expect(screen.getByText('Order line items.')).toBeTruthy()
    const idRow = screen.getByText('id').closest('tr')
    expect(idRow?.textContent).toContain('Primary key')
    expect(idRow?.querySelector('[data-role-color="blue-inverse"]')?.textContent).toBe(
      'Primary key',
    )
    const createdRow = screen.getByText('created_at').closest('tr')
    expect(createdRow?.querySelector('[data-role-color="green-inverse"]')?.textContent).toBe(
      'Time dimension',
    )
    expect(screen.getByRole('heading', { level: 3, name: 'Source table' })).toBeTruthy()
    expect(screen.getByText('raw.orders')).toBeTruthy()
  })

  it('renders the AI context section with its keyword groups', async () => {
    mount()
    await screen.findByRole('heading', { level: 1, name: 'orders' })
    expect(screen.getByRole('heading', { level: 3, name: 'AI context' })).toBeTruthy()
    expect(screen.getByText('Use for revenue questions.')).toBeTruthy()
    expect(screen.getByText('show orders by month', { exact: false })).toBeTruthy()
    const keywordsGroup = document.querySelector('[data-ai-group="keywords"]')
    expect(keywordsGroup?.querySelector('li')).toBeNull()
    expect(within(keywordsGroup as HTMLElement).getByText('orders')).toBeTruthy()
    const synonymsGroup = document.querySelector('[data-ai-group="synonyms"]')
    expect(synonymsGroup?.textContent).toContain('None declared.')
  })

  it('shows the native-object note with no provenance link', async () => {
    mount()
    await screen.findByRole('heading', { level: 1, name: 'orders' })
    expect(screen.getByText('Created in Agnes')).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'See the model' })).toBeNull()
  })

  it('shows the imported-object note and aside facts for an imported, detached object', async () => {
    mount({ path: '/semantic-layer/acme/metric:revenue' })
    await screen.findByRole('heading', { level: 1, name: 'revenue' })
    expect(screen.getByText('Imported from dbt — read-only', { exact: false })).toBeTruthy()
    const seeModel = screen.getByRole('link', { name: 'See the model' })
    expect(seeModel.getAttribute('href')).toBe('/semantic-layer/acme?tab=metrics')
    const facts = document.querySelector('#slb-model-facts dl')
    expect(facts?.textContent).toContain('dbt')
    expect(facts?.textContent).toContain('models/metrics.yml')
    expect(facts?.querySelector('[data-sync="detached"]')?.textContent).toBe('Detached')
    expect(facts?.querySelector('a')?.getAttribute('href')).toBe('/semantic-layer/acme')
  })

  it('renders a metric object with its SQL expression and registry link', async () => {
    mount({ path: '/semantic-layer/acme/metric:revenue' })
    await screen.findByRole('heading', { level: 1, name: 'revenue' })
    expect(screen.getByRole('heading', { level: 3, name: 'SQL expression' })).toBeTruthy()
    expect(screen.getByText('duckdb')).toBeTruthy()
    expect(screen.getByText('SUM(amount)')).toBeTruthy()
    const link = screen.getByRole('link', { name: 'Open in the metric registry →' })
    expect(link.getAttribute('href')).toBe('/admin/semantic-layer/metrics/revenue')
  })

  it('renders a relationship object, linking only the linked side', async () => {
    mount({ path: '/semantic-layer/acme/relationship:orders_to_customers' })
    await screen.findByRole('heading', { level: 1, name: 'orders_to_customers' })
    expect(screen.getByRole('heading', { level: 3, name: 'Linkage' })).toBeTruthy()
    const fromLink = screen.getByRole('link', { name: 'orders' })
    expect(fromLink.getAttribute('href')).toBe('/semantic-layer/acme/dataset:orders')
    expect(screen.queryByRole('link', { name: 'customers' })).toBeNull()
    expect(screen.getByText('customers', { selector: 'span' })).toBeTruthy()
    expect(screen.getByText('customer_id = id')).toBeTruthy()
  })

  it('renders a constraint object with its severity and rule', async () => {
    mount({ path: '/semantic-layer/acme/constraint:orders_must_have_customer' })
    await screen.findByRole('heading', { level: 1, name: 'orders_must_have_customer' })
    expect(screen.getByRole('heading', { level: 3, name: 'Rule' })).toBeTruthy()
    expect(document.querySelector('[data-severity="error"]')?.textContent).toBe('error')
    expect(screen.getByText('customer_id IS NOT NULL')).toBeTruthy()
    expect(screen.getByText('Applies to metrics: revenue')).toBeTruthy()
  })

  it('renders a glossary object with its definition and see-also line', async () => {
    mount({ path: '/semantic-layer/acme/glossary:MRR' })
    await screen.findByRole('heading', { level: 1, name: 'MRR' })
    expect(screen.getByRole('heading', { level: 3, name: 'Definition' })).toBeTruthy()
    expect(screen.getByText('Monthly recurring revenue.')).toBeTruthy()
    expect(screen.getByText('See also: ARR')).toBeTruthy()
  })

  it('shows the admin-only manage door for an admin', async () => {
    mount({ isAdmin: true })
    await screen.findByRole('heading', { level: 1, name: 'orders' })
    const link = screen.getByRole('link', { name: 'Semantic layer health' })
    expect(link.getAttribute('href')).toBe('/admin/semantic-layer')
  })

  it('hides the manage door for a non-admin', async () => {
    mount({ isAdmin: false })
    await screen.findByRole('heading', { level: 1, name: 'orders' })
    expect(screen.queryByRole('link', { name: 'Semantic layer health' })).toBeNull()
  })

  it('shows a not-found state for a 404', async () => {
    mount({ handler: () => json({ detail: 'not found' }, 404) })
    expect(await screen.findByText('This object no longer exists.')).toBeTruthy()
  })

  it('shows a failed state for a server error', async () => {
    mount({ handler: () => json({ detail: 'boom' }, 500) })
    expect(await screen.findByText('Failed to load this object.')).toBeTruthy()
  })
})
