import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import { clickToastAction } from '../../test-toasts'

const PAGE = '/me/artifact-updates'
const calls: { method: string; path: string; body: unknown }[] = []
let reported = false
let instructions: { id: string; text: string; revision_id: string }[] = []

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
  instructions = [{ id: 'si_1', text: 'Answer in Czech', revision_id: 'sr_1' }]
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const raw = req.method === 'GET' ? '' : await req.text()
    const body = raw ? JSON.parse(raw) : null
    calls.push({ method: req.method, path: url.pathname, body })
    if (req.method === 'GET' && url.pathname === '/api/me/artifact-updates')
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
    if (req.method === 'GET' && url.pathname === '/api/me/artifact-updates/settings')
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
    if (req.method === 'GET' && url.pathname === '/api/me/artifact-updates/digests')
      return json([digest()])
    if (req.method === 'POST' && url.pathname === '/api/me/artifact-updates/missed') {
      reported = true
      return json(
        { event_id: 'evt_skipped', reported_at: '2026-10-13T09:00:00Z', already_reported: false },
        201,
      )
    }
    const standing = '/api/v1/agents/ag_1/standing-instructions'
    if (req.method === 'GET' && url.pathname === standing)
      return json({
        source: 'server',
        data: instructions.map((item) => ({
          ...item,
          source: 'web',
          shared: false,
          shared_outdated: false,
          created_at: '2026-10-13T08:00:00Z',
          updated_at: '2026-10-13T08:00:00Z',
        })),
        shared_with_you: [],
        limits: { max_count: 30, max_chars: 4000, count: instructions.length, chars: 15 },
        is_agent_owner: true,
      })
    if (req.method === 'POST' && url.pathname === standing) {
      const item = { id: 'si_2', text: (body as { text: string }).text, revision_id: 'sr_2' }
      instructions = [...instructions, item]
      return json(item, 201)
    }
    if (req.method === 'DELETE' && url.pathname === `${standing}/si_1`) {
      instructions = instructions.filter((item) => item.id !== 'si_1')
      return json({ instruction_id: 'si_1', revision_id: 'sr_3', text: 'Answer in Czech' })
    }
    if (
      req.method === 'POST' &&
      url.pathname === '/api/v1/agents/ag_1/standing-instruction-revisions/sr_3/undo'
    ) {
      instructions = [{ id: 'si_1', text: 'Answer in Czech', revision_id: 'sr_4' }]
      return json({ instruction_id: 'si_1', status: 'active', text: 'Answer in Czech' })
    }
    return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount(standingInstructions = false) {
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
    ...(standingInstructions ? { standing_instructions: true } : {}),
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PAGE] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('Artifact updates', () => {
  it('reports a skipped change from a digest as missed', async () => {
    mount()
    await userEvent.click(await screen.findByRole('button', { name: /2026-10-13/ }))
    await userEvent.click(await screen.findByRole('button', { name: 'Report a missed change' }))
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: 'POST',
        path: '/api/me/artifact-updates/missed',
        body: { event_id: 'evt_skipped' },
      }),
    )
    await waitFor(() =>
      expect(
        screen.queryByRole('button', { name: 'Report a missed change' }),
      ).not.toBeInTheDocument(),
    )
  })

  it('adds, removes and undoes the removal of a standing instruction when the switch is on', async () => {
    mount(true)
    expect(await screen.findByText('Answer in Czech')).toBeInTheDocument()
    expect(screen.queryByText('Rules')).not.toBeInTheDocument()

    await userEvent.type(screen.getByLabelText('Add an instruction'), 'Name the table you used')
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: 'POST',
        path: '/api/v1/agents/ag_1/standing-instructions',
        body: { text: 'Name the table you used' },
      }),
    )
    expect(await screen.findByText('Name the table you used')).toBeInTheDocument()

    const [firstRemove] = screen.getAllByRole('button', { name: 'Remove' })
    if (!firstRemove) throw new Error('no Remove button')
    await userEvent.click(firstRemove)
    await waitFor(() => expect(screen.queryByText('Answer in Czech')).not.toBeInTheDocument())
    clickToastAction('Instruction removed.', 'Undo')
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: 'POST',
        path: '/api/v1/agents/ag_1/standing-instruction-revisions/sr_3/undo',
        body: null,
      }),
    )
    expect(await screen.findByText('Answer in Czech')).toBeInTheDocument()
  })
})
