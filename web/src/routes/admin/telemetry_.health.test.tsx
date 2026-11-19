import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PAGE = '/admin/telemetry/health'
let requested: string[] = []
let assigned: unknown[] = []
let assignable = false

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const OUTCOMES = [
  'accepted',
  'busy',
  'db_unavailable',
  'inbox_full',
  'client_gone_stored',
  'client_gone_lost',
  'too_large',
  'undecodable',
  'unauthorized',
  'unknown_signal',
  'unsupported_media_type',
  'failed',
]

function report(state: 'ok' | 'refusing') {
  const refusing = state === 'refusing'
  return {
    window: '24h',
    generated_at: '2026-10-27T10:00:30Z',
    period: { since: '2026-10-26T10:01:00Z', until: '2026-10-27T10:01:00Z', minutes: 1440 },
    ledger: {
      counting_since: '2026-10-26T08:00:00Z',
      covers_period: true,
      flush_interval_seconds: 10,
      retention_days: 30,
    },
    verdict: {
      state,
      loss_measured: false,
      headline: refusing
        ? 'The receiver refused 12 requests of 3,000 (0.4 %) in the last 24 hours.'
        : 'Nothing refused in the last 24 hours.',
      detail: refusing
        ? 'Clients retry a refused request, so this is not the same as lost data. Missing events are not measured yet.'
        : 'Missing events are not measured yet.',
      evidence: refusing
        ? [
            {
              code: 'busy',
              count: 12,
              text: 'Refused because every slot stayed taken for too long',
            },
          ]
        : [],
    },
    requests: {
      total: 3000,
      refused: refusing ? 12 : 0,
      by_outcome: [
        { outcome: 'accepted', requests: refusing ? 2988 : 3000, share: 0.996 },
        ...(refusing ? [{ outcome: 'busy', requests: 12, share: 0.004 }] : []),
      ],
      by_signal: [{ signal: 'logs', requests: 3000 }],
    },
    series: [
      {
        bucket: '2026-10-27T09:00:00Z',
        outcomes: Object.fromEntries(
          OUTCOMES.map((name) => [name, name === 'accepted' ? 3000 : 0]),
        ),
        utilisation: 0.25,
        wait_ms_max: 40,
        lock_waiters: 0,
      },
    ],
    headroom: {
      slots_per_process: 8,
      wait_limit_ms: 4000,
      thresholds: { utilisation: 0.6, wait_ms: 1000, minutes: 3 },
      requests_per_minute: { mean: 2.1, peak: 9 },
      utilisation: { peak: 0.25, peak_at: '2026-10-27T09:12:00Z' },
      hot_minutes: 0,
      busy_share: 0,
      lock_waits: { peak_waiters: 0, longest_ms: 0, minutes: 0, peak_at: null },
      wait: { measured: 3000, mean_ms: 3, p95_ms: 25, p95_over: false, max_ms: 40 },
      ingest: { measured: 3000, mean_ms: 120, p95_ms: 250, p95_over: false, max_ms: 900 },
      week: {
        utilisation_peak: 0.31,
        wait_ms_max: 80,
        ingest_ms_max: 1200,
        requests_per_minute_peak: 14,
      },
    },
    freshness: {
      sessions_behind: 2,
      oldest_behind_received_at: '2026-10-27T09:59:50Z',
      reports_current_until: '2026-10-27T09:59:50Z',
      lag_seconds: 40,
      queued_jobs: 2,
      running_jobs: 0,
      overdue_seconds: 0,
      failed_jobs_in_period: 0,
      thresholds: { overdue_seconds: 120 },
      behind: false,
    },
    coverage: {
      required: {
        setting: 'session_telemetry.required_for_groups',
        configured: false,
        groups: [],
        people: 0,
        sent: 0,
        never_sent: 0,
        quiet: 0,
        never_sent_people: [],
        quiet_people: [],
      },
      senders: { sent: 31, new_senders: 4 },
      sessions_without_account: {
        sessions_in_period: 120,
        sessions_total: 400,
        sessions_in_period_without_identity: 0,
        identities: [
          {
            id: 'i1',
            kind: 'user_email',
            value: 'bot@example.com',
            last_seen_at: '2026-10-27T09:50:00Z',
            sessions: 120,
            hint_user_email: assignable && assigned.length === 0 ? 'c_dana@example.com' : null,
            suggestion:
              assignable && assigned.length === 0
                ? {
                    user_id: 'u1',
                    email: 'dana@example.com',
                    name: 'Dana Scully',
                    reason: 'contractor',
                    confidence: 'high',
                  }
                : null,
          },
        ].filter(() => assigned.length === 0),
        assign: assignable ? 'allowed' : null,
      },
      rejected: {
        tokens: [
          {
            token_id: 't1',
            token_name: 'telemetry · laptop',
            user_id: 'u1',
            user_email: 'dana@example.com',
            reason: 'pat_expired',
            reason_text: 'The token has expired',
            scheme: null,
            user_agent: 'OTel-OTLP-Exporter-JavaScript/0.208.0',
            user_agents: 1,
            requests: 55,
            first_seen_at: '2026-10-27T08:00:00Z',
            last_seen_at: '2026-10-27T09:58:00Z',
          },
        ],
        by_reason: [{ reason: 'pat_expired', reason_text: 'The token has expired', requests: 55 }],
        identified_requests: 55,
        anonymous_requests: 0,
      },
    },
    blind_spots: [
      {
        title: 'Codex',
        text: 'Codex sends no event counter, so its completeness cannot be measured.',
      },
    ],
  }
}

let state: 'ok' | 'refusing' = 'ok'

beforeEach(() => {
  requested = []
  assigned = []
  assignable = false
  state = 'ok'
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    requested.push(url.pathname + url.search)
    if (url.pathname === '/api/admin/telemetry/health') return json(report(state))
    if (req.method === 'PUT' && url.pathname === '/api/admin/telemetry/identities/i1') {
      assigned.push(await req.json())
      return json({
        id: 'i1',
        kind: 'user_email',
        value: 'bot@example.com',
        user_id: 'u1',
        user_email: 'dana@example.com',
        assigned_by: '1',
        assigned_at: '2026-10-27T10:01:00Z',
        first_seen_at: '2026-10-20T10:00:00Z',
        last_seen_at: '2026-10-27T09:50:00Z',
        sessions: 120,
        reowned_sessions: 118,
      })
    }
    return json({ detail: 'unhandled' }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount(search = '') {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
    telemetry_health: true,
  }
  const router = createAppRouter(
    bootstrap,
    api,
    createMemoryHistory({ initialEntries: [PAGE + search] }),
  )
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

it('shows every section and never says nothing was lost', async () => {
  mount()
  expect(await screen.findByText('Nothing refused')).toBeTruthy()
  expect(screen.getByText('Nothing refused in the last 24 hours.')).toBeTruthy()
  expect(screen.getAllByText('Missing events are not measured yet.').length).toBeGreaterThan(0)
  for (const title of [
    'Verdict',
    'Requests the receiver answered',
    'Headroom',
    'Report freshness',
    'Coverage',
    'Sessions without an account',
    'Tokens the server refuses',
    'What this page cannot see',
  ])
    expect(screen.getByText(title)).toBeTruthy()
  expect(screen.getByText('dana@example.com')).toBeTruthy()
  expect(screen.getByText('The token has expired')).toBeTruthy()
  expect(screen.getByText('OTel-OTLP-Exporter-JavaScript/0.208.0')).toBeTruthy()
  expect(screen.getAllByText(/The token has expired/)).toHaveLength(2)
  expect(screen.getByText('bot@example.com')).toBeTruthy()
  expect(screen.queryByText(/nothing (was )?lost/i)).toBeNull()
  expect(screen.queryByRole('button', { name: 'Assign bot@example.com' })).toBeNull()
  expect(requested).toEqual(['/api/admin/telemetry/health?window=24h'])
})

it('asks for the period in the address and names a refusal', async () => {
  state = 'refusing'
  mount('?window=7d')
  expect(await screen.findByText('Refusing requests')).toBeTruthy()
  expect(
    screen.getByText('The receiver refused 12 requests of 3,000 (0.4 %) in the last 24 hours.'),
  ).toBeTruthy()
  expect(requested).toEqual(['/api/admin/telemetry/health?window=7d'])
})

it('assigns an identity to its suggested account from the page', async () => {
  assignable = true
  mount()
  expect(await screen.findByText('Dana Scully')).toBeTruthy()
  expect(screen.getByText('Contractor address')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Assign bot@example.com' }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByText(/Suggested\. The identity hint is this email/)).toBeTruthy()
  fireEvent.click(within(dialog).getByRole('button', { name: 'Assign' }))
  await waitFor(() => expect(assigned).toEqual([{ user: 'u1' }]))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  await waitFor(() => expect(screen.queryByText('bot@example.com')).toBeNull())
  expect(requested.filter((path) => path.startsWith('/api/admin/telemetry/health'))).toHaveLength(2)
})
