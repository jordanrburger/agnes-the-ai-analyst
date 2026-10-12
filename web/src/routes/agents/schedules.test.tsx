import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PILOT = '/agents/schedules'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown }[] = []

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
    const text = await req.clone().text()
    calls.push({ method: req.method, path: url.pathname, body: text ? JSON.parse(text) : null })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const MORNING = {
  agent_id: 'a1',
  agent_initials: 'AA',
  agent_is_draft: false,
  agent_kind: 'default',
  agent_name: 'Ada',
  agent_slug: 'ada',
  attention_count: 0,
  attention_run_ids: [],
  connection_issues: [],
  enabled: true,
  id: 's1',
  last_dispatch_status: null,
  last_job_id: null,
  last_run: null,
  last_run_at: null,
  name: 'Morning digest',
  next_run_at: '2026-10-01T09:00:00Z',
  prompt: 'Summarize overnight activity',
  run_count: 3,
  schedule: '0 9 * * *',
  schedule_label: 'Every day at 9am',
}
const NEEDS_YOU = {
  ...MORNING,
  id: 's2',
  name: 'Weekly report',
  agent_id: 'a2',
  agent_slug: 'bea',
  agent_name: 'Bea',
  attention_count: 1,
  attention_summary: {
    count: 1,
    all_failed: true,
    last_message: 'Needs a Slack reconnect',
  },
}

function rowOf(name: string) {
  return screen.getByText(name).closest('tr') as HTMLElement
}

function mount(overrides: Record<string, Handler> = {}, entry: string = PILOT) {
  handlers.set('GET /api/v1/agent-schedules', () =>
    json({ data: [MORNING], lapsed_connections: [], runs_available: true }),
  )
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PILOT,
    routes: [{ path: PILOT, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('AgentSchedulesPage', () => {
  it('renders one row per schedule', async () => {
    mount()
    await screen.findByText('Morning digest')
    expect(screen.getByText('Every day at 9am')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Ada' })).toHaveAttribute(
      'href',
      '/agents?open=a1&section=schedules',
    )
  })

  it('renders the Agents/Schedules tab strip with Schedules active', async () => {
    mount()
    await screen.findByText('Morning digest')
    expect(screen.getByRole('tab', { name: 'Schedules' })).toHaveClass('is-active')
    expect(screen.getByRole('tab', { name: 'Agents' })).toHaveAttribute('href', '/agents')
  })

  it('says a schedule is late, and since when, once its run is overdue', async () => {
    const due = new Date(Date.now() - 3 * 60 * 60_000).toISOString()
    const later = new Date(Date.now() + 3 * 60 * 60_000).toISOString()
    mount({
      'GET /api/v1/agent-schedules': () =>
        json({
          data: [
            { ...MORNING, next_run_at: later },
            { ...MORNING, id: 's3', name: 'Missed digest', next_run_at: due },
          ],
          lapsed_connections: [],
          runs_available: true,
        }),
    })
    await screen.findByText('Missed digest')
    expect(within(rowOf('Missed digest')).getByText(/^Late · /)).toHaveAttribute('dateTime', due)
    expect(within(rowOf('Morning digest')).queryByText(/^Late · /)).toBeNull()
  })

  it('says an overdue run waits for the one still running', async () => {
    const due = new Date(Date.now() - 3 * 60 * 60_000).toISOString()
    mount({
      'GET /api/v1/agent-schedules': () =>
        json({
          data: [
            {
              ...MORNING,
              next_run_at: due,
              last_run: { id: 'r1', status: 'running', started_at: due },
            },
          ],
          lapsed_connections: [],
          runs_available: true,
        }),
    })
    await screen.findByText('Morning digest')
    expect(within(rowOf('Morning digest')).getByText('After this run')).toBeInTheDocument()
  })

  it('says a run that is due within the last few minutes is due now', async () => {
    const due = new Date(Date.now() - 60_000).toISOString()
    mount({
      'GET /api/v1/agent-schedules': () =>
        json({
          data: [{ ...MORNING, next_run_at: due }],
          lapsed_connections: [],
          runs_available: true,
        }),
    })
    await screen.findByText('Morning digest')
    expect(within(rowOf('Morning digest')).getByText('Due now')).toBeInTheDocument()
  })

  it('shows the empty state when there are no schedules', async () => {
    mount({
      'GET /api/v1/agent-schedules': () =>
        json({ data: [], lapsed_connections: [], runs_available: true }),
    })
    await screen.findByText('No schedules yet')
  })

  it('shows a lapsed-connection notice with a Reconnect action', async () => {
    mount({
      'GET /api/v1/agent-schedules': () =>
        json({
          data: [MORNING],
          lapsed_connections: [
            { id: 'c1', name: 'Slack', kind: 'expired', href: '/connect/slack' },
          ],
          runs_available: true,
        }),
    })
    await screen.findByText('Morning digest')
    expect(screen.getByText(/The connection to Slack has expired/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Reconnect' })).toHaveAttribute(
      'href',
      '/connect/slack',
    )
  })

  it('lists a schedule needing attention above the table', async () => {
    mount({
      'GET /api/v1/agent-schedules': () =>
        json({ data: [MORNING, NEEDS_YOU], lapsed_connections: [], runs_available: true }),
    })
    await screen.findByText('Needs a Slack reconnect')
  })

  it('filters client-side by name, agent and prompt', async () => {
    mount({
      'GET /api/v1/agent-schedules': () =>
        json({ data: [MORNING, NEEDS_YOU], lapsed_connections: [], runs_available: true }),
    })
    await screen.findByText('Morning digest')
    await userEvent.type(screen.getByLabelText('Search schedules'), 'weekly')
    const table = screen.getByRole('table')
    expect(within(table).queryByText('Morning digest')).toBeNull()
    expect(within(table).getByText('Weekly report')).toBeInTheDocument()
  })

  it('runs a schedule now from its row actions', async () => {
    mount({
      'POST /api/v1/agents/ada/schedules/s1/runs': () => json({ job_id: 'j1' }, 202),
    })
    await screen.findByText('Morning digest')
    await userEvent.click(within(rowOf('Morning digest')).getByRole('button', { name: 'Run now' }))
    await screen.findByText('Run started')
    expect(
      calls.some((c) => c.method === 'POST' && c.path === '/api/v1/agents/ada/schedules/s1/runs'),
    ).toBe(true)
  })

  it('pauses a schedule and reports it', async () => {
    mount({
      'PATCH /api/v1/agents/ada/schedules/s1': () => json({ ...MORNING, enabled: false }),
    })
    await screen.findByText('Morning digest')
    await userEvent.click(within(rowOf('Morning digest')).getByRole('button', { name: 'Pause' }))
    await screen.findByText('Schedule paused')
    const patch = calls.find(
      (c) => c.method === 'PATCH' && c.path === '/api/v1/agents/ada/schedules/s1',
    )
    expect(patch?.body).toEqual({ enabled: false })
  })

  it('deletes after confirmation and reports it', async () => {
    mount({
      'DELETE /api/v1/agents/ada/schedules/s1': () => new Response(null, { status: 204 }),
    })
    await screen.findByText('Morning digest')
    await userEvent.click(within(rowOf('Morning digest')).getByRole('button', { name: 'Delete' }))
    const dialog = screen.getByRole('dialog', { name: 'Delete schedule?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await screen.findByText('Schedule deleted')
  })

  it('disables mutating actions on a row whose agent has no slug', async () => {
    mount({
      'GET /api/v1/agent-schedules': () =>
        json({
          data: [{ ...MORNING, agent_slug: null }],
          lapsed_connections: [],
          runs_available: true,
        }),
    })
    await screen.findByText('Morning digest')
    const row = rowOf('Morning digest')
    expect(within(row).getByRole('button', { name: 'Run now' })).toBeDisabled()
    expect(within(row).getByRole('button', { name: 'Pause' })).toBeDisabled()
    expect(within(row).getByRole('button', { name: 'Delete' })).toBeDisabled()
    expect(within(row).queryByRole('link', { name: 'Edit' })).toBeNull()
  })

  it('opens the run-history side panel on row activation', async () => {
    mount({
      'GET /api/v1/agents/ada/runs': () => json({ data: [], has_more: false }),
    })
    await screen.findByText('Morning digest')
    await userEvent.click(screen.getByText('Morning digest'))
    expect(await screen.findByRole('dialog')).toHaveTextContent('Morning digest')
    expect(
      calls.some(
        (c) =>
          c.method === 'GET' &&
          c.path === '/api/v1/agents/ada/runs' &&
          new URL('http://x' + c.path).searchParams === undefined,
      ) || calls.some((c) => c.method === 'GET' && c.path === '/api/v1/agents/ada/runs'),
    ).toBe(true)
  })

  it('reports a load failure', async () => {
    mount({ 'GET /api/v1/agent-schedules': () => json({ detail: 'boom' }, 500) })
    await screen.findByText('Failed to load: boom')
  })

  it('shows only the empty state, no blocked panel or filters, when there are no schedules', async () => {
    mount({
      'GET /api/v1/agent-schedules': () =>
        json({ data: [], lapsed_connections: [], runs_available: false }),
    })
    await screen.findByText('No schedules yet')
    expect(document.querySelector('[data-state-kind="blocked"]')).toBeNull()
    expect(screen.queryByRole('combobox', { name: 'Sort schedules' })).toBeNull()
  })

  it('shows the blocked panel when runs are unavailable', async () => {
    mount({
      'GET /api/v1/agent-schedules': () =>
        json({ data: [MORNING], lapsed_connections: [], runs_available: false }),
    })
    await screen.findByText('Morning digest')
    const panel = document.querySelector('[data-state-kind="blocked"]')
    expect(panel).not.toBeNull()
    expect(panel).toHaveTextContent(/doesn't keep a record of what each run did/)
    expect(within(rowOf('Morning digest')).queryByRole('button', { name: 'Run now' })).toBeNull()
  })

  it('narrows the list to the filter named in ?show=', async () => {
    mount(
      {
        'GET /api/v1/agent-schedules': () =>
          json({ data: [MORNING, NEEDS_YOU], lapsed_connections: [], runs_available: true }),
      },
      PILOT + '?show=attention',
    )
    await screen.findAllByText('Weekly report')
    expect(screen.queryByText('Morning digest')).toBeNull()
  })

  it('ignores a ?show= filter that would match nothing', async () => {
    mount(
      {
        'GET /api/v1/agent-schedules': () =>
          json({ data: [MORNING, NEEDS_YOU], lapsed_connections: [], runs_available: true }),
      },
      PILOT + '?show=paused',
    )
    await screen.findByText('Morning digest')
    expect(rowOf('Morning digest')).not.toBeNull()
  })

  it('opens the runs named in the hash and shows older runs still asking first', async () => {
    mount(
      {
        'GET /api/v1/agent-schedules': () =>
          json({
            data: [MORNING, { ...NEEDS_YOU, attention_run_ids: ['r-old'] }],
            lapsed_connections: [],
            runs_available: true,
          }),
        'GET /api/v1/agents/bea/runs': () =>
          json({
            data: [
              {
                id: 'r-new',
                agent_id: 'a2',
                status: 'succeeded',
                asks_owner: false,
                needs_attention: false,
              },
            ],
            has_more: false,
          }),
        'GET /api/v1/agents/bea/runs/r-old': () =>
          json({
            id: 'r-old',
            agent_id: 'a2',
            status: 'needs_input',
            asks_owner: true,
            needs_attention: true,
          }),
      },
      PILOT + '#schedule-s2',
    )
    await screen.findByText('Still asking for you — older than the runs below')
    expect(screen.getByText('Recent')).toBeInTheDocument()
    expect(screen.getByText('needs_input')).toBeInTheDocument()
    expect(screen.getByText('succeeded')).toBeInTheDocument()
  })

  it('drops the still-asking runs from the open history once they are dismissed', async () => {
    let attention = ['r-old']
    mount(
      {
        'GET /api/v1/agent-schedules': () =>
          json({
            data: [MORNING, { ...NEEDS_YOU, attention_run_ids: attention }],
            lapsed_connections: [],
            runs_available: true,
          }),
        'GET /api/v1/agents/bea/runs': () =>
          json({
            data: [
              {
                id: 'r-new',
                agent_id: 'a2',
                status: 'succeeded',
                asks_owner: false,
                needs_attention: false,
              },
            ],
            has_more: false,
          }),
        'GET /api/v1/agents/bea/runs/r-old': () =>
          json({
            id: 'r-old',
            agent_id: 'a2',
            status: 'needs_input',
            asks_owner: true,
            needs_attention: true,
          }),
        'POST /api/v1/agent-runs/attention/acknowledge': () => {
          attention = []
          return json({ acknowledged: 1 })
        },
      },
      PILOT + '#schedule-s2',
    )
    await screen.findByText('Still asking for you — older than the runs below')
    ;(document.querySelector('[data-needs-dismiss-all]') as HTMLElement).click()
    await vi.waitFor(() =>
      expect(
        screen.queryByText('Still asking for you — older than the runs below'),
      ).not.toBeInTheDocument(),
    )
    expect(await screen.findByText('succeeded')).toBeInTheDocument()
  })
})
