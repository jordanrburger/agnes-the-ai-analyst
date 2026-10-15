import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PAGE = '/me/personal-agent'
const calls: { method: string; path: string; body: unknown }[] = []
let reported = false

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function digest() {
  return {
    id: 'pdg_1',
    local_date: '2026-10-13',
    timezone: 'UTC',
    state: 'delivered',
    created_at: '2026-10-13T08:00:00Z',
    delivered_at: '2026-10-13T08:00:05Z',
    items: [
      {
        id: 'pad_1',
        event_id: 'evt_parked',
        summary: 'Pricing table moved',
        created_at: '2026-10-12T10:00:00Z',
        artifact_id: 'a_1',
        artifact_title: 'Pricing',
        artifact_url: null,
      },
    ],
    skipped: [
      {
        event_id: 'evt_skipped',
        kind: 'version',
        created_at: '2026-10-12T11:00:00Z',
        reported,
        artifact_id: 'a_2',
        artifact_title: 'Travel policy',
        artifact_url: null,
      },
    ],
    unavailable_count: 0,
  }
}

beforeEach(() => {
  calls.length = 0
  reported = false
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const body = req.method === 'GET' ? null : await req.json()
    calls.push({ method: req.method, path: url.pathname, body })
    if (req.method === 'GET' && url.pathname === '/api/me/personal-agent')
      return json({
        provisioned: true,
        agent_id: 'ag_1',
        state: 'active',
        pause_reason: null,
        checkpoint_position: 4,
        spend: {
          period: '2026-10',
          cap_usd: 2,
          settled_usd: 0.01,
          outstanding_usd: 0,
          unknown_count: 0,
          remaining_usd: 1.99,
          exhausted: false,
        },
        rules: [],
        batches: [],
        pending_digest_items: 0,
        missed_reports: reported ? 1 : 0,
      })
    if (req.method === 'GET' && url.pathname === '/api/me/personal-agent/settings')
      return json({
        auto_follow: true,
        digest_local_time: '08:00',
        digest_local_time_source: 'instance_default',
        timezone: 'UTC',
        timezone_source: 'instance_default',
        backfill_state: 'done',
        backfill_done_at: null,
        paused: false,
        pause_reason: null,
      })
    if (req.method === 'GET' && url.pathname === '/api/me/personal-agent/digests')
      return json([digest()])
    if (req.method === 'POST' && url.pathname === '/api/me/personal-agent/missed') {
      reported = true
      return json(
        { event_id: 'evt_skipped', reported_at: '2026-10-13T09:00:00Z', already_reported: false },
        201,
      )
    }
    return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'person@example.com', name: 'Pat', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PAGE] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('Your artifact agent', () => {
  it('reports a skipped change from a digest as missed', async () => {
    mount()
    await userEvent.click(await screen.findByRole('button', { name: /2026-10-13/ }))
    await userEvent.click(await screen.findByRole('button', { name: 'Report a missed change' }))
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: 'POST',
        path: '/api/me/personal-agent/missed',
        body: { event_id: 'evt_skipped' },
      }),
    )
    await waitFor(() =>
      expect(
        screen.queryByRole('button', { name: 'Report a missed change' }),
      ).not.toBeInTheDocument(),
    )
  })
})
