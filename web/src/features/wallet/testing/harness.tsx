import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'
import { WALLET_SECTIONS } from '../shell/nav'
import {
  ALLOWANCES,
  EXPOSURE,
  FUNDING_USERS,
  LEDGER_PAGE,
  MANDATES,
  MERCHANTS,
  NOTICES,
  OVERVIEW_V2,
  PEOPLE,
  PURCHASE_PAGE,
  RECONCILIATION,
} from './fixtures'

export type Handler = (req: Request) => Response | Promise<Response>

const handlers = new Map<string, Handler>()
export const requests: Request[] = []

export function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

export function handle(method: string, path: string, fn: Handler) {
  handlers.set(`${method} ${path}`, fn)
}

export function stubFetch() {
  beforeEach(() => {
    handlers.clear()
    requests.length = 0
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = new Request(input, init)
      requests.push(req.clone())
      const url = new URL(req.url)
      const handler = handlers.get(`${req.method} ${url.pathname}`)
      if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
      return handler(req)
    })
  })
  afterEach(() => vi.unstubAllGlobals())
}

function walletDefaults() {
  handle('GET', '/api/v1/wallet/overview', () => json(OVERVIEW_V2))
  handle('GET', '/api/v1/wallet/finance/purchases', () => json(PURCHASE_PAGE))
  handle('GET', '/api/v1/wallet/merchants', () => json(MERCHANTS))
  handle('GET', '/api/v1/wallet/allowances', () => json(ALLOWANCES))
  handle('GET', '/api/v1/wallet/notices', () => json(NOTICES))
  handle('GET', '/api/v1/wallet/finance/mandates', () => json(MANDATES))
  handle('GET', '/api/v1/wallet/finance/reconciliation', () => json(RECONCILIATION))
  handle('GET', '/api/v1/wallet/finance/ledger', () => json(LEDGER_PAGE))
  handle('GET', '/api/v1/wallet/finance/exposure', () => json(EXPOSURE))
  handle('GET', '/api/v1/wallet/people', () => json(PEOPLE))
  handle('GET', '/api/v1/wallet/finance/funding-users', () => json(FUNDING_USERS))
}

export function requestsTo(method: string, path: string): Request[] {
  return requests.filter((r) => r.method === method && new URL(r.url).pathname === path)
}

export function renderAt(
  path: string,
  overrides: Record<string, Handler> = {},
  options: { brand?: string } = {},
) {
  walletDefaults()
  for (const [key, fn] of Object.entries(overrides)) handlers.set(key, fn)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: options.brand ?? 'Agnes' },
    route: path,
    routes: WALLET_SECTIONS.map((s) => ({ path: s.path, spa: true })),
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

export function rowWith(text: string) {
  const row = screen.getByText(text).closest('tr')
  if (!row) throw new Error(`no row for ${text}`)
  return within(row)
}

export async function bodyOf(method: string, path: string) {
  const req = requests.find((r) => r.method === method && new URL(r.url).pathname === path)
  if (!req) throw new Error(`no ${method} ${path}`)
  const text = await req.text()
  return text ? JSON.parse(text) : null
}
