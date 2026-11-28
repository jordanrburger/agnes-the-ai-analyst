import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render } from '@testing-library/react'
import { afterEach, beforeEach, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'
import {
  CONSENT,
  DEPUTIES,
  LIST,
  OWNER_ID,
  READINESS_PROBED,
  APPROVAL,
  READINESS_RED,
  RUN_LIVE,
  RUN_LIVE_DETAIL,
  RUNS_SUMMARY,
  RUN_TEST,
  RUN_TEST_DETAIL,
  SHOW,
  VERSION_1,
  WF_ID,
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

function defaults() {
  handlers.set('GET /api/workflows', () => json({ data: LIST }))
  handlers.set(`GET /api/workflows/${WF_ID}`, (req) =>
    json(new URL(req.url).searchParams.get('version') === '1' ? VERSION_1 : SHOW),
  )
  handlers.set(`GET /api/workflows/${WF_ID}/readiness`, (req) =>
    json(new URL(req.url).searchParams.get('probe') === 'true' ? READINESS_PROBED : READINESS_RED),
  )
  handlers.set(`GET /api/workflows/${WF_ID}/consents`, () => json({ data: [CONSENT] }))
  handlers.set(`GET /api/workflows/${WF_ID}/deputies`, () => json(DEPUTIES))
  handlers.set(`GET /api/workflows/${WF_ID}/form`, () =>
    json({ detail: { error: 'form_not_available', message: 'no form' } }, 404),
  )
  handlers.set(`GET /api/workflows/${WF_ID}/runs`, () => json({ data: [RUN_LIVE, RUN_TEST] }))
  handlers.set(`GET /api/workflows/${WF_ID}/runs/summary`, () => json(RUNS_SUMMARY))
  handlers.set(`GET /api/workflow-runs/${RUN_LIVE.id}`, () => json(RUN_LIVE_DETAIL))
  handlers.set(`GET /api/workflow-runs/${RUN_TEST.id}`, () => json(RUN_TEST_DETAIL))
  handlers.set('GET /api/workflow-approvals', () => json({ data: [APPROVAL] }))
  handlers.set('GET /api/workflow-tasks', () => json({ data: [] }))
  handlers.set('GET /api/artifacts/people', () =>
    json({ data: [{ user_id: 'u-new', email: 'new@example.com', name: 'Nina New' }] }),
  )
}

export function requestsTo(method: string, path: string): Request[] {
  return requests.filter((r) => r.method === method && new URL(r.url).pathname === path)
}

export async function bodyOf(method: string, path: string) {
  const req = requestsTo(method, path)[0]
  if (!req) throw new Error(`no ${method} ${path}`)
  const text = await req.text()
  return text ? JSON.parse(text) : null
}

export interface Viewer {
  id: string
  email: string
  isAdmin?: boolean
}

export const OWNER: Viewer = { id: OWNER_ID, email: 'owner@example.com' }

export let latestRouter: ReturnType<typeof createAppRouter> | null = null

export function renderAt(
  path: string,
  overrides: Record<string, Handler> = {},
  viewer: Viewer = OWNER,
) {
  defaults()
  for (const [key, fn] of Object.entries(overrides)) handlers.set(key, fn)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: viewer.id, email: viewer.email, name: 'Tester', is_admin: viewer.isAdmin ?? false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: path,
    routes: [
      { path: '/workflows', spa: true },
      { path: '/workflows/{artifact_id}', spa: true },
      { path: '/admin/service-workflows', spa: true, chrome: 'admin' },
      { path: '/admin/service-workflows/{artifact_id}', spa: true, chrome: 'admin' },
      { path: '/workflow-runs/{run_id}/settle', spa: true },
      { path: '/workflow-approvals/{approval_id}', spa: true },
    ],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  const rendered = render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  latestRouter = router
  return Object.assign(rendered, { router })
}
