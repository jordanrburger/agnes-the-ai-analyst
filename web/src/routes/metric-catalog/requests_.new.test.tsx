import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PAGE = '/metric-catalog/requests/new?artifact=a1&version=2&query=revenue&result=r1'
const PREFILL = 'GET /api/certification-requests/prefill'
const SUGGEST = 'GET /api/certification-requests/suggestions'
const FILE = 'POST /api/certification-requests'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; search: string; body: unknown }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const text = req.method === 'GET' ? '' : await req.clone().text()
    calls.push({
      method: req.method,
      path: url.pathname,
      search: url.search,
      body: text ? JSON.parse(text) : null,
    })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: 'u1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: '/metric-catalog/requests/new', spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PAGE] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

const PREFILLED = {
  artifact_id: 'a1',
  artifact_title: 'Quarterly report',
  version_number: 2,
  query_name: 'revenue',
  result_id: 'r1',
  target: { kind: 'metric', id: 'revenue/mrr', label: 'MRR' },
}

describe('Request certification from a report', () => {
  it('asks the reader to pick the target, then files it with the report as the occurrence', async () => {
    handlers.set(PREFILL, () => json(PREFILLED))
    handlers.set(SUGGEST, () =>
      json({
        metrics: [],
        certified_queries: [],
        requests: [
          {
            id: 'req1',
            question: 'Certify MRR',
            metric_id: 'revenue/mrr',
            certified_query_id: null,
            votes: 2,
          },
        ],
      }),
    )
    handlers.set(FILE, () =>
      json(
        {
          outcome: 'voted',
          vote_added: true,
          request: {
            id: 'req1',
            status: 'open',
            question: 'Certify MRR',
            votes: 3,
            occurrence_count: 2,
            created_at: '2026-10-01T00:00:00Z',
          },
        },
        200,
      ),
    )
    mount()
    expect(await screen.findByText(/Quarterly report/)).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Send request' }))
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(0)

    await userEvent.click(screen.getByRole('combobox', { name: /The number should come from/ }))
    await userEvent.click(
      await screen.findByRole('option', { name: /The metric behind this number: MRR/ }),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Send request' }))

    await waitFor(() => expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1))
    const prefill = calls.find((c) => c.path.endsWith('/prefill'))!
    expect(prefill.search).toContain('artifact=a1')
    const body = calls.find((c) => c.method === 'POST')!.body as Record<string, unknown>
    expect(body.metric_id).toBe('revenue/mrr')
    expect(body.occurrence).toEqual({
      artifact_id: 'a1',
      version_number: 2,
      query_name: 'revenue',
      result_id: 'r1',
    })
    expect(await screen.findByText(/Your vote was added/)).toBeVisible()
  })

  it('says the report is unavailable when the prefill is refused', async () => {
    handlers.set(PREFILL, () =>
      json({ detail: { code: 'artifact_not_found', message: 'no' } }, 404),
    )
    mount()
    expect(await screen.findByText(/is not available to you/)).toBeVisible()
  })
})
