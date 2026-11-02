import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PAGE = '/metric-catalog/revenue/mrr'
const DETAIL = 'GET /api/metrics/revenue%2Fmrr'
const PREVIEW = 'GET /api/metric-approvals/revenue%2Fmrr/preview'
const PREVIEW_DRAFT = 'POST /api/metric-approvals/revenue%2Fmrr/preview'
const APPROVE = 'PUT /api/metric-approvals/revenue%2Fmrr'
const WAITING = 'GET /api/metric-catalog/revenue%2Fmrr/waiting'
const RESOLUTION = 'POST /api/semantic-feedback/fb1/resolution'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const OWNER = { user_id: 'u1', email: 'ada@example.com' }

const ROW = {
  id: 'revenue/mrr',
  name: 'mrr',
  display_name: 'MRR',
  category: 'revenue',
  domain: 'revenue',
  source: 'manual',
  table_name: 'subs',
  sql: 'SELECT 1',
  model: null,
  approval: { state: 'none', owner: OWNER, scope: 'contract' },
  capabilities: { can_manage: true, can_assign_owner: false },
}

const previewBody = (hash: string, sql: string) => ({
  metric_id: 'revenue/mrr',
  owner: OWNER,
  contract: {
    table: 'subs_tbl',
    aggregate: 'SUM(amount)',
    required_predicates: ["status = 'active'"],
    time_column: 'billed_on',
    timezone: 'UTC',
    dimensions: ['country'],
    grains: [],
  },
  definition_hash: 'contract-hash',
  metric_definition_hash: hash,
  eligible: true,
  findings: [],
  canonical_sql: sql,
  warnings: [],
})

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const text = req.method === 'GET' ? '' : await req.clone().text()
    calls.push({ method: req.method, path: url.pathname, body: text ? JSON.parse(text) : null })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

function withReference(reference: Record<string, unknown>) {
  return {
    ...ROW,
    approval: {
      ...ROW.approval,
      state: 'approved',
      reference: {
        certified_query_id: 'q1',
        certified_query_slug: 'monthly-revenue',
        reference_request: null,
        last_compared_at: null,
        ...reference,
      },
    },
  }
}

function mount() {
  handlers.set(DETAIL, () => json(ROW))
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: 'u1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: '/metric-catalog/$', spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PAGE] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

const puts = () => calls.filter((c) => c.method === 'PUT')

async function reviewAndAcknowledge() {
  await screen.findByRole('button', { name: 'Approve' })
  await userEvent.click(
    screen.getByRole('checkbox', { name: /I compared the required predicates/ }),
  )
}

describe('Metric detail', () => {
  it('shows how many time values cannot be converted once a cast is chosen', async () => {
    handlers.set(PREVIEW, () => json(previewBody('metric-hash-1', 'SELECT 1')))
    handlers.set(PREVIEW_DRAFT, async (req) => {
      const draft = (await req.json()) as { time_column_cast?: string | null }
      return json({
        ...previewBody('metric-hash-1', 'SELECT 1'),
        invalid_time_count: draft.time_column_cast ? 7 : null,
      })
    })
    mount()
    await screen.findByRole('button', { name: 'Approve' })
    expect(screen.queryByRole('status')).toBeNull()

    await userEvent.click(screen.getByRole('combobox', { name: 'Convert text to date' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Text to date' }))

    expect((await screen.findByRole('status')).textContent).toContain('7')
  })

  it('approves an edited contract against the reviewed metric hash', async () => {
    handlers.set(PREVIEW, () => json(previewBody('metric-hash-1', 'SELECT 1')))
    handlers.set(APPROVE, () => json({ ...ROW.approval, state: 'approved', approval_id: 'a1' }))
    mount()
    await screen.findByRole('button', { name: 'Approve' })

    await userEvent.click(screen.getByText('week'))
    const predicate = screen.getByRole('textbox', { name: "predicate for status = 'active'" })
    await userEvent.clear(predicate)
    await userEvent.type(predicate, "status = 'paid'")
    await userEvent.click(screen.getByRole('button', { name: 'Apply required predicates' }))
    await reviewAndAcknowledge()
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))

    await waitFor(() => expect(puts()).toHaveLength(1))
    const body = puts()[0]!.body as {
      contract: { required_predicates: string[]; grains: string[] }
      expected_definition_hash: string
    }
    expect(body.expected_definition_hash).toBe('metric-hash-1')
    expect(body.contract.required_predicates).toEqual(["status = 'paid'"])
    expect(body.contract.grains).toEqual(['week'])
  })

  it('keeps the draft and sends no second PUT when the definition changed', async () => {
    let previews = 0
    handlers.set(PREVIEW, () => {
      previews += 1
      return json(
        previews === 1
          ? previewBody('metric-hash-1', 'SELECT 1')
          : previewBody('metric-hash-2', 'SELECT 2'),
      )
    })
    handlers.set(APPROVE, () =>
      json(
        {
          detail: {
            code: 'definition_changed',
            message: 'the metric changed since it was reviewed',
          },
        },
        409,
      ),
    )
    mount()
    await screen.findByRole('button', { name: 'Approve' })
    await userEvent.click(screen.getByText('day'))
    await reviewAndAcknowledge()
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))

    expect(await screen.findByText(/The metric changed while you were reviewing it/)).toBeVisible()
    expect(await screen.findByText(/the canonical SQL changed/)).toBeVisible()
    expect(puts()).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Approve' })).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByText('day').closest('button')).toHaveAttribute('aria-pressed', 'true')
  })

  it('keeps the editor and the draft when reloading the changed metric fails', async () => {
    let previews = 0
    handlers.set(PREVIEW, () => {
      previews += 1
      return previews === 1
        ? json(previewBody('metric-hash-1', 'SELECT 1'))
        : json({ detail: 'boom' }, 500)
    })
    handlers.set(APPROVE, () =>
      json({ detail: { code: 'definition_changed', message: 'changed' } }, 409),
    )
    mount()
    await screen.findByRole('button', { name: 'Approve' })
    await userEvent.click(screen.getByText('day'))
    await reviewAndAcknowledge()
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))

    expect(await screen.findByText(/reloading it failed/)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Approve' })).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByText('day').closest('button')).toHaveAttribute('aria-pressed', 'true')
  })

  it('links a live reference and warns when it lapsed', async () => {
    mount()
    handlers.set(DETAIL, () =>
      json(withReference({ state: 'lapsed', reason: 'certification_revoked' })),
    )
    expect(await screen.findByRole('link', { name: 'monthly-revenue' })).toBeVisible()
    expect(screen.getByRole('alert')).toBeVisible()
  })

  it('shows a deleted reference as plain text without a link or a stale link target', async () => {
    mount()
    handlers.set(DETAIL, () =>
      json(withReference({ state: 'lapsed', reason: 'query_deleted', certified_query_slug: null })),
    )
    expect(await screen.findByText('q1')).toBeVisible()
    expect(screen.queryByRole('link', { name: 'q1' })).toBeNull()
    expect(screen.queryByRole('link', { name: 'monthly-revenue' })).toBeNull()
  })

  it('lists what waits on the owner and resolves a report with a note', async () => {
    handlers.set(WAITING, () =>
      json({
        metric_id: 'revenue/mrr',
        owner_user_id: 'u1',
        findings: [{ id: 'p1', title: 'Refunds excluded', address: null, created_at: null }],
        reports: [{ id: 'fb1', question: 'Why zero?', comment: null, created_at: null }],
      }),
    )
    handlers.set(RESOLUTION, () => json({ id: 'fb1', status: 'resolved', resolved_by: 'u1' }))
    mount()

    expect(await screen.findByRole('link', { name: /Refunds excluded/ })).toBeVisible()
    const row = screen
      .getAllByRole('button', { name: 'Resolve' })
      .find((b) => !b.closest('[role="dialog"]'))
    if (!row) throw new Error('no Resolve button on the report row')
    await userEvent.click(row)
    const dialog = await screen.findByRole('dialog', { name: /Resolve this report/ })
    await userEvent.type(within(dialog).getByRole('textbox'), 'Fixed the filter')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Resolve' }))

    await waitFor(() =>
      expect(calls.find((c) => `${c.method} ${c.path}` === RESOLUTION)?.body).toEqual({
        resolution_note: 'Fixed the filter',
      }),
    )
  })
})
