import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

export type Handler = (req: Request) => Response | Promise<Response>

const handlers = new Map<string, Handler>()
const requests: Request[] = []
const rendered: ReturnType<typeof createAppRouter>[] = []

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
  afterEach(async () => {
    for (const router of rendered.splice(0))
      await waitFor(() =>
        expect(router.state.status === 'idle' && !router.state.isLoading).toBe(true),
      )
    vi.unstubAllGlobals()
  })
}

export async function bodyOf(method: string, path: string) {
  const req = requests.find((r) => r.method === method && new URL(r.url).pathname === path)
  if (!req) throw new Error(`no ${method} ${path}`)
  const text = await req.text()
  return text ? JSON.parse(text) : null
}

export function renderAt(
  path: string,
  routes: Record<string, Handler>,
  options: {
    isAdmin?: boolean
    canReadTranscripts?: boolean
    canChat?: boolean
    memoryReview?: Bootstrap['memory_review']
  } = {},
) {
  handlers.set('GET /api/memory/domains', () =>
    json({ domains: [{ id: 'md_finance', slug: 'finance', name: 'Finance' }] }),
  )
  handlers.set('GET /api/sharing/groups', () =>
    json([{ id: 'everyone', name: 'Everyone', is_everyone: true }]),
  )
  for (const [key, fn] of Object.entries(routes)) handlers.set(key, fn)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: {
      id: '1',
      email: 'ada@example.com',
      name: 'Ada',
      is_admin: options.isAdmin ?? true,
      can_chat: options.canChat,
      can_read_transcripts: options.canReadTranscripts ?? options.isAdmin ?? true,
    },
    csrf_token: 'csrf-test',
    memory_review: options.memoryReview,
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: path,
    routes: [
      { path: new URL(path, 'http://localhost').pathname, spa: true },
      { path: '/admin/improvement', spa: true },
      { path: '/admin/improvement/{rest:path}', spa: true },
    ],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  rendered.push(router)
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

export async function followLink(
  router: ReturnType<typeof renderAt>,
  name: string,
): Promise<string> {
  const start = router.state.location.pathname
  await userEvent.setup().click(await screen.findByRole('link', { name }))
  await waitFor(() => expect(router.state.location.pathname).not.toBe(start))
  return router.state.location.pathname
}

export function proposal(overrides: Record<string, unknown> = {}) {
  return {
    id: 'prop_1',
    target_kind: 'memory',
    action: 'create',
    target_id: null,
    status: 'verified',
    subject: 'bench',
    title: 'Bench',
    statement: 'Bench is is_bench',
    scope: 'all',
    audience: 'all',
    audience_hint: null,
    domain_ids: ['md_finance'],
    conflict_item_ids: [],
    support_distinct_users: 2,
    evidence_count: 3,
    evidence_people: 2,
    evidence_conversations: 3,
    signal_kinds: { user_corrected: 3 },
    shared_with: {
      kind: 'groups',
      groups: ['Finance readers'],
      unshared_domains: [],
      narrowed_by: [],
    },
    directive_findings: [],
    policy_decision: null,
    decided_by: null,
    decided_at: null,
    decision_note: null,
    created_at: '2026-10-10T09:00:00Z',
    semantic: null,
    evaluation: null,
    retargeted_from: null,
    can_decide: true,
    ...overrides,
  }
}

export function item(overrides: Record<string, unknown> = {}) {
  return {
    id: 'mitem_1',
    status: 'active',
    revision: 1,
    provenance: 'proposal',
    verification: 'verified',
    legacy_required: false,
    title: 'Bench',
    statement: 'Bench is the is_bench flag',
    entities: [],
    scope: 'all',
    audience: 'all',
    domain_ids: ['md_finance'],
    shared_with: {
      kind: 'groups',
      groups: ['Finance readers'],
      unshared_domains: [],
      narrowed_by: [],
    },
    proposal_id: 'prop_1',
    updated_at: '2026-10-10T09:00:00Z',
    ...overrides,
  }
}
