import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PAGE = '/certified-queries/monthly-revenue'
const DETAIL = 'GET /api/certified-queries/monthly-revenue'
const CERTIFY = 'PUT /api/certified-queries/q1/certification'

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
  id: 'q1',
  slug: 'monthly-revenue',
  title: 'Monthly revenue',
  question: 'What was revenue in a month?',
  sql: 'SELECT SUM(amount) AS revenue FROM subs WHERE month = $month',
  parameters: [{ name: 'month', type: 'string', required: true }],
  metric_id: null,
  owner: OWNER,
  definition_hash: 'hash-1',
  created_by: 'u1',
  created_by_email: 'ada@example.com',
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-01T00:00:00Z',
  certification: { state: 'uncertified' },
  capabilities: { can_manage: true },
  reference: null,
}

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
    routes: [{ path: '/certified-queries/$', spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PAGE] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

const puts = () => calls.filter((c) => c.method === 'PUT')

async function fillAndSubmit() {
  await userEvent.type(await screen.findByLabelText('Reference value of month'), '2026-01')
  await userEvent.click(screen.getByLabelText('Expected result (JSON)'))
  await userEvent.paste('{"columns": ["revenue"], "rows": [[1250]]}')
  await userEvent.click(screen.getByRole('checkbox', { name: /I reviewed the SQL/ }))
  await userEvent.click(screen.getByRole('button', { name: 'Certify' }))
}

describe('Certified query detail', () => {
  it('certifies against the reviewed definition hash with typed reference values', async () => {
    handlers.set(CERTIFY, () => json({ ...ROW, certification: { state: 'certified' } }))
    mount()
    await fillAndSubmit()

    await waitFor(() => expect(puts()).toHaveLength(1))
    expect(puts()[0]!.body).toEqual({
      reference_params: { month: '2026-01' },
      expected_result: { columns: ['revenue'], rows: [[1250]] },
      tolerance: {},
      expected_definition_hash: 'hash-1',
    })
  })

  it('shows the bounded diff of a mismatch and keeps the draft', async () => {
    handlers.set(CERTIFY, () =>
      json(
        {
          detail: {
            code: 'reference_mismatch',
            message: 'the result does not match the expected result',
            diff: {
              kind: 'cells',
              expected_rows: 1,
              actual_rows: 1,
              mismatched_rows: 1,
              differences: [{ row: 0, column: 'revenue', expected: 1250, actual: 1300 }],
            },
          },
        },
        422,
      ),
    )
    mount()
    await fillAndSubmit()

    const diff = await screen.findByText(/1300/)
    expect(diff).toHaveTextContent('1250')
    expect(screen.getByLabelText('Reference value of month')).toHaveValue('2026-01')
    expect(puts()).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Certify' })).toHaveAttribute('aria-disabled', 'true')
  })
})
