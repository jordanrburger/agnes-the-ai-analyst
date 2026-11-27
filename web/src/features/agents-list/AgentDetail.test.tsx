import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import { failedOfLast } from './AgentDetail'
import type { AgentIndexRow } from './model'

const toastMock = vi.hoisted(() =>
  vi.fn(
    (..._args: unknown[]) =>
      () =>
        undefined,
  ),
)
vi.mock('../../patterns/toast', async (original) => ({
  ...(await original<typeof import('../../patterns/toast')>()),
  toast: toastMock,
}))

beforeEach(() => {
  toastMock.mockReset()
  toastMock.mockImplementation(() => () => undefined)
})

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  window.localStorage.clear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  document.getElementById('nav-agents')?.remove()
})

function agent(overrides: Partial<AgentIndexRow>): AgentIndexRow {
  return {
    id: 'a1',
    slug: 'close-checker',
    name: 'Close checker',
    listed: true,
    role: 'Flags unreconciled ledger lines',
    status: 'ready',
    is_default: false,
    mine: true,
    editable: true,
    deletable: true,
    voice_enabled: false,
    personal_agent: false,
    updated_at: '2026-10-09T10:00:00Z',
    counts: { knowledge: 1, tools: 0, schedules: 0 },
    ownership: {
      kind: 'mine',
      owner_name: null,
      owner_active: true,
      via_groups: [],
      via_everyone: false,
    },
    sharing: null,
    ingredients: ['Finance ledger'],
    tools_unavailable: 0,
    attention: 0,
    asking: 0,
    running: false,
    failed: false,
    stuck: false,
    ...overrides,
  }
}

const shared = (o: Partial<AgentIndexRow['ownership']> = {}) => ({
  mine: false,
  editable: false,
  deletable: false,
  ownership: {
    kind: 'shared',
    owner_name: 'Finn Okafor',
    owner_active: true,
    via_groups: ['Finance', 'Sales Ops'],
    via_everyone: false,
    ...o,
  },
})

const SCHEDULE = {
  id: 's1',
  agent_id: 'a2',
  agent_slug: 'pipeline-digest',
  agent_name: 'Pipeline digest',
  agent_initials: 'PD',
  agent_is_draft: false,
  agent_kind: 'named',
  name: 'Monday digest',
  schedule: 'cron 0 8 * * 1',
  schedule_label: 'Mondays at 08:00 UTC',
  enabled: true,
  next_run_at: '2099-01-05T08:00:00Z',
  run_count: 3,
  attention_count: 0,
  attention_run_ids: [],
  connection_issues: [],
  attention_summary: null,
}

const ASKED = {
  ...SCHEDULE,
  attention_count: 1,
  attention_run_ids: ['r1'],
  attention_summary: {
    all_failed: false,
    count: 1,
    last_at: '2026-10-09T08:00:00Z',
    last_status: 'needs_input',
    last_message: 'Which region?',
    fix: { kind: 'conversation', label: 'Answer', href: '/chat?session=old-1' },
  },
}

const AGENTS = [
  agent({ id: 'a2', name: 'Pipeline digest', slug: 'pipeline-digest' }),
  agent({
    id: 'a4',
    name: 'Partner deal-desk',
    slug: 'partner',
    ...shared(),
  }),
  agent({ id: 'a5', name: 'Table finder', slug: 'table-finder', status: 'draft', ...shared() }),
  agent({
    id: 'a6',
    name: 'Renewal risk summary',
    slug: 'renewal',
    ...shared({ owner_name: 'Lea Moreau', owner_active: false, via_groups: ['Finance'] }),
  }),
  agent({ id: 'a0', name: '', slug: null, is_default: true, role: null }),
]

function reachOf(id: string, owner = 'Finn Okafor') {
  return json({
    agent_id: id,
    owner_name: owner,
    areas: [
      {
        area: 'data',
        open_ended: false,
        hidden_count: 0,
        items: [{ type: 'table', id: 't1', name: 'Finance ledger' }],
      },
    ],
    acts_as_owner: [],
    acts_as_owner_hidden: 0,
  })
}

const detailEntry = (entry: string) =>
  /[?&]open=/.test(entry) && !/[?&](schedule|drawer)=/.test(entry)
    ? `${entry}&schedule=none`
    : entry

function mount(
  overrides: Record<string, Handler> = {},
  entry = '/agents?open=a2',
  schedules: unknown[] = [SCHEDULE],
) {
  handlers.set('GET /api/v1/agent-schedules', () =>
    json({ data: schedules, attention_total: 0, lapsed_connections: [], runs_available: true }),
  )
  for (const a of AGENTS) {
    handlers.set(`GET /api/v1/agents/${a.id}/reach`, () => reachOf(a.id))
    handlers.set(`GET /api/v1/agents/${a.id}`, () =>
      json({ id: a.id, greeting: null, instructions: '' }),
    )
    if (a.slug)
      handlers.set(`GET /api/v1/agents/${a.slug}/runs`, () => json({ data: [], has_more: false }))
  }
  handlers.set('GET /api/v1/agents/index', () =>
    json({
      agents: AGENTS,
      attention_total: 0,
      chat_enabled: true,
      can_chat: true,
      is_admin: false,
      run_cancel_enabled: true,
    }),
  )
  handlers.set('GET /api/marketplace/items', () =>
    json({ items: [], page: 1, page_size: 100, available_sorts: [] }),
  )
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'dana@example.com', name: 'Dana', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/agents',
    routes: [
      { path: '/agents', spa: true },
      { path: '/agents/schedules', spa: true },
    ],
  }
  const router = createAppRouter(
    bootstrap,
    api,
    createMemoryHistory({ initialEntries: [detailEntry(entry)] }),
  )
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

const run = (o: Record<string, unknown>) => ({
  id: 'r1',
  agent_id: 'a2',
  status: 'succeeded',
  trigger_kind: 'schedule',
  trigger_ref: 's1',
  started_at: '2026-10-09T08:00:00Z',
  session_id: null,
  can_cancel: false,
  needs_attention: false,
  asks_owner: false,
  content_withheld: false,
  usage: {},
  ...o,
})

describe('Agent panel for someone it is shared with', () => {
  it('says whose access each area uses, and calmly names a connection that uses the owner’s account', async () => {
    mount(
      {
        'GET /api/v1/agents/a4/reach': () =>
          json({
            agent_id: 'a4',
            owner_name: 'Finn Okafor',
            areas: [
              {
                area: 'data',
                access: 'owner',
                open_ended: true,
                hidden_count: 0,
                items: [{ type: 'data_package', id: 'p1', name: 'Sales pipeline' }],
              },
              {
                area: 'skills',
                access: 'owner',
                open_ended: false,
                hidden_count: 0,
                items: [{ type: 'skill', id: 'sk1', name: 'SQL helper' }],
              },
              {
                area: 'connections',
                access: 'viewer',
                open_ended: false,
                hidden_count: 0,
                items: [
                  {
                    type: 'connection',
                    id: 'k1',
                    name: 'Keboola',
                    acts_as_owner: true,
                    href: '/me/connections',
                  },
                  { type: 'connection', id: 'g1', name: 'GitHub' },
                ],
              },
            ],
            acts_as_owner: [{ name: 'Keboola' }],
            acts_as_owner_hidden: 0,
          }),
      },
      '/agents?open=a4',
    )
    expect(
      await screen.findByText('Data: anything you and Finn can both reach'),
    ).toBeInTheDocument()
    expect(screen.getByText('Skills: your access, within what Finn attached')).toBeInTheDocument()
    expect(screen.getByText('Connections: sign in as you')).toBeInTheDocument()
    expect(screen.getByText('All you and Finn can both reach')).toBeInTheDocument()
    const connections = screen.getByRole('definition', { name: 'Connections' })
    const keboola = within(connections).getByText('Keboola').closest('.resource-chip')!
    expect(keboola).toHaveAttribute('data-state', 'ok')
    expect(keboola.tagName).toBe('SPAN')
    expect(keboola).toHaveTextContent('as Finn')
    expect(keboola).toHaveTextContent(', uses Finn’s account')
    expect(keboola).not.toHaveTextContent('anything you change')
    const sentence =
      'Keboola uses Finn’s account: anything you change through this agent happens under Finn’s account.'
    expect(screen.getAllByText(sentence)).toHaveLength(1)
    expect(screen.getByText(sentence).closest('.resource-chip')).toBeNull()
    expect(within(connections).getByText('GitHub').closest('.resource-chip')).toHaveAttribute(
      'data-state',
      'ok',
    )
  })

  it('says when the owner’s side of a connection is broken, without a fix for the viewer', async () => {
    mount(
      {
        'GET /api/v1/agents/a4/reach': () =>
          json({
            agent_id: 'a4',
            owner_name: 'Finn Okafor',
            areas: [
              {
                area: 'connections',
                access: 'viewer',
                open_ended: false,
                hidden_count: 0,
                items: [
                  {
                    type: 'connection',
                    id: 'k1',
                    name: 'Keboola',
                    acts_as_owner: true,
                    owner_state: 'expired',
                    fix_href: '/me/connections',
                  },
                ],
              },
            ],
            acts_as_owner: [{ name: 'Keboola' }],
            acts_as_owner_hidden: 0,
          }),
      },
      '/agents?open=a4',
    )
    expect(
      await screen.findByText('Keboola isn’t connected on Finn’s side, so runs that need it fail.'),
    ).toBeInTheDocument()
    const chip = within(screen.getByRole('definition', { name: 'Connections' }))
      .getByText('Keboola')
      .closest('.resource-chip')!
    expect(chip).toHaveAttribute('data-state', 'broken')
    expect(chip.tagName).toBe('SPAN')
    expect(chip).not.toHaveTextContent('as Finn')
    expect(screen.queryByRole('link', { name: /Keboola/ })).toBeNull()
    expect(screen.queryByText(/uses Finn’s account: anything/)).toBeNull()
  })

  it('introduces each area with the sentence the server sends', async () => {
    mount(
      {
        'GET /api/v1/agents/a4/reach': () =>
          json({
            agent_id: 'a4',
            owner_name: 'Finn Okafor',
            areas: [
              {
                area: 'data',
                access: 'owner',
                heading: 'Finn’s access, only',
                open_ended: false,
                hidden_count: 0,
                items: [{ type: 'data_package', id: 'p1', name: 'Sales pipeline' }],
              },
            ],
            acts_as_owner: [],
            acts_as_owner_hidden: 0,
          }),
      },
      '/agents?open=a4',
    )
    expect(await screen.findByText('Data: Finn’s access, only')).toBeInTheDocument()
    expect(screen.queryByText('Data: Finn’s access')).toBeNull()
  })

  it('shows only the viewer’s own runs, never how the owner’s schedules are going', async () => {
    const asked: string[] = []
    mount(
      {
        'GET /api/v1/agents/partner/runs': (req) => {
          asked.push(new URL(req.url).searchParams.get('mine') ?? '')
          return json({
            data: [
              run({
                id: 'm1',
                agent_id: 'a4',
                trigger_kind: 'chat',
                trigger_ref: null,
                status: 'needs_input',
                attention_reason: 'Which quarter?',
              }),
              run({ id: 'm2', agent_id: 'a4', status: 'succeeded', summary: 'Found 4 deals' }),
            ],
            has_more: false,
          })
        },
      },
      '/agents?open=a4',
    )
    expect(screen.queryByText(/Recent runs are failing/)).toBeNull()
    expect(screen.queryByText(/schedules ran/)).toBeNull()
    expect(await screen.findByRole('list', { name: 'Your runs' })).toBeInTheDocument()
    expect(screen.queryByRole('columnheader')).toBeNull()
    expect(screen.queryByText(/Asked you something/)).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'History' }))
    const drawer = await screen.findByRole('dialog')
    expect(await within(drawer).findByText('Only your own runs are listed.')).toBeInTheDocument()
    expect(within(drawer).getAllByText('Asked Finn something').length).toBeGreaterThan(0)
    expect(asked.length).toBeGreaterThan(0)
    expect(asked.every((mine) => mine === 'true')).toBe(true)
  })

  it('names a shared draft as not published yet, with who is still building it', async () => {
    mount({}, '/agents?open=a5')
    await screen.findByRole('heading', { name: 'Table finder' })
    expect(document.querySelector('.actor-header__meta')).toHaveTextContent(
      'Finn Okafor’s · Draft · Shared with you via Finance, Sales Ops',
    )
    expect(
      screen.getByText('Finn is still building it, so answers may change.'),
    ).toBeInTheDocument()
  })

  it('says the owner left, greys out what it works with, and who can hand it over', async () => {
    const { container } = mount(
      { 'GET /api/v1/agents/a6/reach': () => reachOf('a6', 'Lea Moreau') },
      '/agents?open=a6',
    )
    await screen.findByRole('heading', { name: 'Renewal risk summary' })
    expect(document.querySelector('.actor-header__meta')).toHaveTextContent(
      /^Unavailable · Lea Moreau’s/,
    )
    expect(screen.getByText('Its owner left')).toBeInTheDocument()
    expect(screen.getByText(/Ask an admin to hand it over\./)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Start chat/ })).toBeNull()
    expect(await screen.findByText('It can’t use any of this right now.')).toBeInTheDocument()
    expect(container.querySelector('.agent-reach[data-unavailable]')).not.toBeNull()
  })
})

describe('Agent panel for the owner', () => {
  it('says a run that has gone on too long in the note, and its row still reads status and time', async () => {
    const started = new Date(Date.now() - 3 * 3600_000).toISOString()
    const { container } = mount({}, '/agents?open=a2', [
      {
        ...SCHEDULE,
        last_run: {
          id: 'r7',
          status: 'running',
          started_at: started,
          asks_owner: false,
          needs_attention: false,
        },
      },
    ])
    expect(
      await screen.findByText(/has been running for 3\s+h/, { selector: '.note__item-title' }),
    ).toBeInTheDocument()
    const row = container.querySelector<HTMLElement>('[data-activity-id="s1"]')!
    expect(row.querySelector('[data-tone="stuck"]')).not.toBeNull()
    expect(row).toHaveTextContent(/Last run: Running too long · 3\s+h/)
  })

  it('says the last run the way its history does: what happened, then when', async () => {
    const newest = new Date(Date.now() - 26 * 3600_000).toISOString()
    const older = new Date(Date.now() - 4 * 86_400_000).toISOString()
    const failed = (id: string, started_at: string) =>
      run({ id, status: 'failed', started_at, error_message: 'Timed out' })
    const { container } = mount(
      {
        'GET /api/v1/agents/pipeline-digest/runs': () =>
          json({ data: [failed('f1', newest), failed('f2', older)], has_more: false }),
      },
      '/agents?open=a2',
      [
        {
          ...SCHEDULE,
          last_run: {
            id: 'f1',
            status: 'failed',
            started_at: newest,
            acknowledged_at: '2026-10-10T00:00:00Z',
            asks_owner: false,
            needs_attention: false,
          },
        },
      ],
    )
    const latest = await screen.findByRole('list', { name: 'Latest runs' })
    const row = container.querySelector<HTMLElement>('[data-activity-id="s1"]')!
    expect(row).toHaveTextContent('Last run: Failed · yesterday')
    expect(within(latest).getByRole('button', { name: /^Failed 2×, yesterday$/ })).toBeVisible()
  })

  it('waits for the schedules instead of saying there are none', async () => {
    handlers.set('GET /api/v1/agent-schedules', () => new Promise<Response>(() => {}))
    mount(
      {
        'GET /api/v1/agents/index': () =>
          json({
            agents: AGENTS.map((a) =>
              a.id === 'a2' ? { ...a, counts: { ...a.counts, schedules: 2 } } : a,
            ),
            attention_total: 0,
            chat_enabled: true,
            can_chat: true,
            is_admin: false,
          }),
        'GET /api/v1/agent-schedules': () => new Promise<Response>(() => {}),
      },
      '/agents?open=a2',
    )
    await screen.findByRole('heading', { name: 'Pipeline digest' })
    expect(screen.queryByText('No schedules')).toBeNull()
  })

  it('answers a question in a new chat that quotes it and links back to the run', async () => {
    mount({}, '/agents?open=a2', [ASKED])
    const answer = await screen.findByRole('link', { name: 'Answer' })
    const url = new URL(answer.getAttribute('href')!, 'http://x')
    expect(url.pathname).toBe('/chat')
    expect(url.searchParams.get('session')).toBeNull()
    expect(url.searchParams.get('agent')).toBe('pipeline-digest')
    expect(url.searchParams.get('q')).toContain('“Which region?”')
    expect(url.searchParams.get('q')).toContain('/agents?open=a2&schedule=s1')
  })

  describe('marking a question as handled', () => {
    const acks: { keepalive: boolean }[] = []
    let undo: (() => void) | undefined
    const removed = vi.fn()
    const setup = () => {
      acks.length = 0
      undo = undefined
      removed.mockClear()
      vi.useFakeTimers({ shouldAdvanceTime: true })
      document.body.insertAdjacentHTML(
        'beforeend',
        '<a id="nav-agents"><span class="rail-i-attn">2</span></a>',
      )
      toastMock.mockImplementation((...args: unknown[]) => {
        const opts = args[2] as { action?: { onClick: () => void } } | undefined
        if (opts?.action) undo = opts.action.onClick
        return removed
      })
      mount(
        {
          'GET /api/v1/agents/index': () =>
            json({
              agents: AGENTS.map((a) =>
                a.id === 'a2' ? { ...a, attention: acks.length > 0 ? 0 : 1 } : a,
              ),
              attention_total: acks.length > 0 ? 1 : 2,
              chat_enabled: true,
              can_chat: true,
              is_admin: false,
            }),
          'POST /api/v1/agent-runs/attention/acknowledge': (req) => {
            acks.push({ keepalive: req.keepalive })
            return json({ acknowledged: 1, count: 1 })
          },
        },
        '/agents?open=a2',
        [ASKED],
      )
      return userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    }
    const badge = () => document.querySelector('#nav-agents .rail-i-attn')

    it('waits 8 seconds, shows it handled everywhere at once, and Undo puts it back', async () => {
      const user = setup()
      await user.click(
        await screen.findByRole('button', { name: 'Mark “Monday digest” as handled' }),
      )
      expect(document.querySelector('.note__item')).toBeNull()
      expect(document.querySelector('.actor-header__meta')).not.toHaveTextContent('Needs you')
      await waitFor(() => expect(badge()).toHaveTextContent('1'))
      undo!()
      expect(await screen.findByRole('link', { name: 'Answer' })).toBeInTheDocument()
      await waitFor(() => expect(badge()).toHaveTextContent('2'))
      vi.advanceTimersByTime(9000)
      expect(acks).toEqual([])
      await user.click(screen.getByRole('button', { name: 'Mark “Monday digest” as handled' }))
      vi.advanceTimersByTime(7000)
      expect(acks).toEqual([])
      vi.advanceTimersByTime(1500)
      await waitFor(() => expect(acks).toHaveLength(1))
      await waitFor(() => expect(badge()).toHaveTextContent('1'))
    }, 20000)

    it('sends a pending mark when the page goes away', async () => {
      const user = setup()
      await user.click(
        await screen.findByRole('button', { name: 'Mark “Monday digest” as handled' }),
      )
      window.dispatchEvent(new Event('pagehide'))
      await waitFor(() => expect(acks).toHaveLength(1))
      expect(acks[0]!.keepalive).toBe(true)
      vi.advanceTimersByTime(9000)
      expect(acks).toHaveLength(1)
    }, 20000)
  })

  it('keeps Answer on a run that asked something, whatever the note shows', async () => {
    mount(
      {
        'GET /api/v1/agents/pipeline-digest/runs': () =>
          json({
            data: [run({ status: 'needs_input', attention_reason: 'Which region?' })],
            has_more: false,
          }),
        'GET /api/v1/agents/pipeline-digest/runs/r1/transcript': () =>
          json({
            run_id: 'r1',
            status: 'needs_input',
            complete: true,
            messages: [],
            purchases: [],
          }),
      },
      '/agents?open=a2',
    )
    await userEvent.click(await screen.findByRole('button', { name: 'History' }))
    await userEvent.click(await screen.findByRole('button', { name: /^Needs you/ }))
    const drawer = await screen.findByRole('dialog')
    expect(within(drawer).getByRole('link', { name: 'Answer' }).getAttribute('href')).toMatch(
      /^\/chat\?agent=pipeline-digest&q=/,
    )
  })

  it('goes back one layer at a time with Esc: the run, then the drawer', async () => {
    mount(
      {
        'GET /api/v1/agents/pipeline-digest/runs': () =>
          json({ data: [run({ summary: 'All fine' })], has_more: false }),
        'GET /api/v1/agents/pipeline-digest/runs/r1/transcript': () =>
          json({ run_id: 'r1', status: 'succeeded', complete: true, messages: [], purchases: [] }),
      },
      '/agents?open=a2',
    )
    await userEvent.click(await screen.findByRole('button', { name: 'History' }))
    await userEvent.click(await screen.findByRole('button', { name: /^Found something/ }))
    expect(await screen.findByRole('heading', { name: 'Conversation' })).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('heading', { name: 'Conversation' })).toBeNull())
    expect(screen.getByRole('dialog', { name: /Run history/ })).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog', { name: /Run history/ })).toBeNull())
  })

  it.each([
    {
      cost_usd: 0.015143,
      cost_complete: false,
      cost_accounting: 'partial',
      shown: '$0.0151 recorded so far (partial)',
    },
    {
      cost_usd: null,
      cost_complete: false,
      cost_accounting: 'unavailable',
      shown: 'Cost unavailable',
    },
    { cost_usd: 0, cost_complete: true, cost_accounting: 'recorded', shown: '$0.00' },
    { cost_usd: 0.17, cost_complete: null, cost_accounting: null, shown: '$0.17' },
    { cost_usd: 0, cost_complete: null, cost_accounting: null, shown: null },
  ])('qualifies a stopped run’s recorded cost as $cost_accounting', async ({ shown, ...cost }) => {
    mount({
      'GET /api/v1/agents/pipeline-digest/runs': () =>
        json({
          data: [run({ status: 'cancelled', end_reason: 'cancelled', ...cost })],
          has_more: false,
        }),
      'GET /api/v1/agents/pipeline-digest/runs/r1/transcript': () =>
        json({ run_id: 'r1', status: 'cancelled', complete: true, messages: [], purchases: [] }),
    })
    await userEvent.click(await screen.findByRole('button', { name: 'History' }))
    await userEvent.click(await screen.findByRole('button', { name: /^Stopped/ }))
    const drawer = await screen.findByRole('dialog')
    if (shown === null) expect(drawer).not.toHaveTextContent('$0.00')
    else expect(drawer).toHaveTextContent(shown)
  })

  it('shows a failed run you started yourself in the note, with Run again, not as needing you', async () => {
    const calls: string[] = []
    mount(
      {
        'GET /api/v1/agents/index': () =>
          json({
            agents: AGENTS.map((a) => (a.id === 'a2' ? { ...a, failed: true } : a)),
            attention_total: 0,
            chat_enabled: true,
            can_chat: true,
            is_admin: false,
          }),
        'POST /api/v1/agents/pipeline-digest/schedules/s1/runs': () => {
          calls.push('retry')
          return json({ job_id: 'j1', run_id: 'r2' })
        },
      },
      '/agents?open=a2',
      [
        {
          ...SCHEDULE,
          last_run: {
            id: 'r5',
            status: 'failed',
            started_at: '2026-10-11T08:00:00Z',
            error_message: 'The ledger table was not reachable.',
            asks_owner: false,
            needs_attention: false,
          },
        },
      ],
    )
    const item = (await screen.findByText(/Your run of/)).closest('.note__item') as HTMLElement
    expect(item).toHaveTextContent('Your run of Monday digest failed')
    expect(within(item).getByRole('button', { name: 'See run' })).toBeInTheDocument()
    await userEvent.click(within(item).getByRole('button', { name: 'Run again' }))
    await waitFor(() => expect(calls).toEqual(['retry']))
    expect(document.querySelector('.actor-header__meta')).toHaveTextContent(/^Failed/)
  })

  it('asks before stopping a stuck run, and dismisses it until the next one gets stuck', async () => {
    const started = new Date(Date.now() - 20 * 3600_000).toISOString()
    const stopped: string[] = []
    const dismissed: string[] = []
    mount(
      {
        'POST /api/v1/agent-runs/r7/cancel': () => {
          stopped.push('r7')
          return json({ run_id: 'r7', status: 'requested' })
        },
        'POST /api/v1/agents/pipeline-digest/runs/r7/acknowledge': () => {
          dismissed.push('r7')
          return json({ id: 'r7', status: 'running', needs_attention: false })
        },
      },
      '/agents?open=a2',
      [
        {
          ...SCHEDULE,
          last_run: {
            id: 'r7',
            status: 'running',
            started_at: started,
            asks_owner: false,
            needs_attention: false,
          },
        },
      ],
    )
    const item = (await screen.findByText(/has been running for/)).closest(
      '.note__item',
    ) as HTMLElement
    await userEvent.click(within(item).getByRole('button', { name: 'Stop' }))
    const confirm = await screen.findByRole('dialog', { name: 'Stop this run?' })
    await userEvent.click(within(confirm).getByRole('button', { name: 'Cancel' }))
    expect(stopped).toEqual([])
    await userEvent.click(within(item).getByRole('button', { name: 'Stop' }))
    await userEvent.click(screen.getByRole('button', { name: 'Stop run' }))
    await waitFor(() => expect(stopped).toEqual(['r7']))
    await userEvent.click(
      screen.getByRole('button', { name: 'Dismiss “Monday digest”. A later stuck run asks again' }),
    )
    expect(screen.queryByText(/has been running for/)).toBeNull()
    await waitFor(() => expect(dismissed).toEqual(['r7']))
  })

  it('leaves out a stuck run that was already dismissed', async () => {
    const started = new Date(Date.now() - 20 * 3600_000).toISOString()
    mount({}, '/agents?open=a2', [
      {
        ...SCHEDULE,
        last_run: {
          id: 'r7',
          status: 'running',
          started_at: started,
          stuck_dismissed_at: new Date().toISOString(),
          asks_owner: false,
          needs_attention: false,
        },
      },
    ])
    await screen.findAllByText('Monday digest')
    expect(screen.queryByText(/has been running for/)).toBeNull()
  })

  it('scrolls only the panel to a schedule a link points at, never the page', async () => {
    const intoView: Element[] = []
    const scrolled: Element[] = []
    vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (this: Element) {
      intoView.push(this)
    })
    const scrollTo = vi.fn(function (this: Element) {
      scrolled.push(this)
    })
    Object.defineProperty(HTMLElement.prototype, 'scrollTo', {
      configurable: true,
      value: scrollTo,
    })
    const windowScroll = vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
    try {
      const { container } = mount({}, '/agents?open=a2&schedule=s1')
      await waitFor(() => expect(scrolled.length).toBeGreaterThan(0))
      expect(scrolled.every((el) => el === container.querySelector('.agent-detail__scroll'))).toBe(
        true,
      )
      expect(intoView.filter((el) => el.closest('.agent-detail'))).toEqual([])
      expect(
        windowScroll.mock.calls.flat().every((arg) => !arg || (arg as ScrollToOptions).top === 0),
      ).toBe(true)
      expect(window.scrollY).toBe(0)
    } finally {
      delete (HTMLElement.prototype as { scrollTo?: unknown }).scrollTo
    }
  })

  it('says when schedules could not load, with Try again, instead of an empty table', async () => {
    let fail = true
    mount({
      'GET /api/v1/agent-schedules': () =>
        fail
          ? json({ detail: 'nope' }, 500)
          : json({
              data: [SCHEDULE],
              attention_total: 0,
              lapsed_connections: [],
              runs_available: true,
            }),
    })
    expect(await screen.findByText(/Couldn’t load schedules/)).toBeInTheDocument()
    fail = false
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('Monday digest')).toBeInTheDocument()
    expect(screen.queryByText(/Couldn’t load schedules/)).toBeNull()
  })

  it('folds an empty schedules and works-with section into one line with its add action', async () => {
    mount(
      {
        'GET /api/v1/agents/a2/reach': () =>
          json({ agent_id: 'a2', areas: [], acts_as_owner: [], acts_as_owner_hidden: 0 }),
      },
      '/agents?open=a2',
      [],
    )
    expect(await screen.findByText('No schedules')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Add schedule' })).toHaveAttribute(
      'href',
      '/agents/build?open=a2&section=schedules',
    )
    expect(await screen.findByText('Works with nothing yet')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Attach data or skills' })).toHaveAttribute(
      'href',
      '/agents/build?open=a2',
    )
    expect(screen.queryByRole('region', { name: 'Schedules' })).toBeNull()
    expect(screen.queryByRole('region', { name: 'Works with' })).toBeNull()
  })

  it('offers adding a description as an inline action', async () => {
    mount(
      {
        'GET /api/v1/agents/index': () =>
          json({
            agents: AGENTS.map((a) => (a.id === 'a2' ? { ...a, role: null } : a)),
            attention_total: 0,
            chat_enabled: true,
            can_chat: true,
            is_admin: false,
          }),
      },
      '/agents?open=a2',
    )
    expect(await screen.findByRole('link', { name: 'Add one' })).toHaveAttribute(
      'href',
      '/agents/build?open=a2',
    )
  })
})

describe('Who can use it', () => {
  const sharing = (visibility: string, groups: string[], pending: string[] = []) => ({
    visibility,
    groups,
    pending,
    rejected: [],
    rejected_notes: {},
    approval_required: false,
  })
  const withAgent = (patch: Partial<AgentIndexRow>) => ({
    'GET /api/v1/agents/index': () =>
      json({
        agents: AGENTS.map((a) => (a.id === 'a2' ? { ...a, ...patch } : a)),
        attention_total: 0,
        chat_enabled: true,
        can_chat: true,
        is_admin: false,
      }),
  })

  it('lists the groups the owner shared it with as chips, and sums them up in the header', async () => {
    mount(
      withAgent({
        sharing: sharing('groups', ['Finance', 'Sales Ops']),
      }),
      '/agents?open=a2',
    )
    const heading = await screen.findByRole('heading', { name: 'Who can use it' })
    const section = heading.closest('section') ?? heading.parentElement!.parentElement!
    const groups = within(section).getByRole('list', { name: 'Groups' })
    expect(
      within(groups)
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual(['Finance', 'Sales Ops'])
    expect(document.querySelector('.actor-header__meta')).toHaveTextContent(
      'Yours · Shared with Finance, Sales Ops',
    )
  })

  it('shows group shares waiting for approval as pending chips, apart from the groups that can use it', async () => {
    mount(withAgent({ sharing: sharing('shared', ['Finance'], ['Security']) }), '/agents?open=a2')
    const waiting = await screen.findByRole('list', { name: 'Waiting for approval' })
    const chip = within(waiting).getByText('Security').closest('.resource-chip')
    expect(chip).toHaveAttribute('data-state', 'pending')
    expect(within(waiting).getByText(/Waiting for approval/)).toBeInTheDocument()
    expect(
      screen.getByText('Waiting for approval', { selector: 'span:not(.tw\\:sr-only)' }),
    ).toBeInTheDocument()
    const groups = screen.getByRole('list', { name: 'Groups' })
    expect(within(groups).getByText('Finance')).toBeInTheDocument()
    expect(within(groups).queryByText('Security')).toBeNull()
    expect(document.querySelector('.actor-header__meta')).toHaveTextContent(
      'Yours · Shared with Finance · 1 waiting for approval',
    )
  })

  it('never shows pending shares to someone it is shared with', async () => {
    mount(
      {
        'GET /api/v1/agents/index': () =>
          json({
            agents: AGENTS.map((a) =>
              a.id === 'a4' ? { ...a, sharing: sharing('shared', ['Finance'], ['Security']) } : a,
            ),
            attention_total: 0,
            chat_enabled: true,
            can_chat: true,
            is_admin: false,
          }),
      },
      '/agents?open=a4',
    )
    await screen.findByRole('heading', { name: 'Who can use it' })
    expect(screen.queryByRole('list', { name: 'Waiting for approval' })).toBeNull()
    expect(screen.queryByText('Security')).toBeNull()
  })

  it('says Private when it is not shared, and Everyone when everyone can use it', async () => {
    const access = async () => within(await screen.findByRole('region', { name: 'Who can use it' }))
    const first = mount({}, '/agents?open=a2')
    expect((await access()).getByText('Private')).toBeInTheDocument()
    first.unmount()
    mount(
      withAgent({
        sharing: sharing('everyone', []),
      }),
      '/agents?open=a2',
    )
    expect((await access()).getByText('Everyone')).toBeInTheDocument()
  })

  it('tells someone it is shared with which groups give them access, and whose agent it is in the header', async () => {
    mount({}, '/agents?open=a4')
    await screen.findByRole('heading', { name: 'Who can use it' })
    expect(screen.getByText('Shared with you via')).toBeInTheDocument()
    const groups = screen.getByRole('list', { name: 'Groups' })
    expect(within(groups).getByText('Finance')).toBeInTheDocument()
    expect(within(groups).getByText('Sales Ops')).toBeInTheDocument()
    expect(document.querySelector('.actor-header__meta')).toHaveTextContent(
      'Finn Okafor’s · Shared with you via Finance, Sales Ops',
    )
    expect(screen.queryByText(/Uses Finn’s access/)).toBeNull()
    expect(screen.queryByRole('button', { name: 'Share' })).toBeNull()
  })
})

describe('What the panel says', () => {
  it('counts failures and runs from the runs themselves, leaving out one still going', () => {
    const page = (statuses: string[], has_more = false) => ({
      data: statuses.map((status, i) => ({
        id: `r${i}`,
        status,
        started_at: new Date(Date.UTC(2026, 9, 10, 12 - i)).toISOString(),
      })) as never,
      has_more,
      next_cursor: null,
    })
    const first = new Date(Date.UTC(2026, 9, 10, 4)).toISOString()
    const runs = [
      'failed',
      'succeeded',
      'failed',
      'failed',
      'succeeded',
      'failed',
      'succeeded',
      'failed',
      'failed',
      'succeeded',
    ]
    expect(failedOfLast(first, page(runs))).toBe('6 of the last 9 runs failed')
    expect(failedOfLast(first, page(['running', ...runs.slice(0, 8)]))).toBe(
      '5 of the last 8 runs failed',
    )
    expect(
      failedOfLast(
        new Date(Date.UTC(2026, 9, 10, 11)).toISOString(),
        page(['failed', 'failed', 'ok']),
      ),
    ).toBe('The last 2 runs failed')
    expect(failedOfLast(first, page(runs.slice(0, 3), true))).toBeNull()
    expect(failedOfLast(first, page(['failed', 'succeeded', 'succeeded']))).toBeNull()
  })

  it('leads with the description and leaves the prompt and greeting to the builder', async () => {
    const asked: string[] = []
    mount(
      {
        'GET /api/v1/agents/a2': () => {
          asked.push('detail')
          return json({ id: 'a2', greeting: 'Hi', instructions: 'Check the ledger.' })
        },
      },
      '/agents?open=a2',
    )
    const heading = await screen.findByRole('heading', { level: 2, name: 'Pipeline digest' })
    expect(screen.getAllByRole('heading', { level: 1 }).map((h) => h.textContent)).toEqual([
      'Agents',
    ])
    const panel = heading.closest<HTMLElement>('.agent-detail')!
    expect(await within(panel).findByText('Flags unreconciled ledger lines')).toBeInTheDocument()
    expect(panel).not.toHaveTextContent('Check the ledger.')
    expect(screen.queryByRole('heading', { name: 'About' })).toBeNull()
    expect(asked).toEqual([])
  })

  it('names a run going too long as Running too long in its history', async () => {
    const started = new Date(Date.now() - 7 * 3_600_000).toISOString()
    mount(
      {
        'GET /api/v1/agents/pipeline-digest/runs': () =>
          json({ data: [run({ status: 'running', started_at: started })], has_more: false }),
      },
      '/agents?open=a2',
    )
    await userEvent.click(await screen.findByRole('button', { name: 'History' }))
    const drawer = await screen.findByRole('dialog', { name: /Run history/ })
    const row = await within(drawer).findByRole('button', { name: /^Running too long/ })
    expect(row).toHaveTextContent('7 h')
  })

  it('says Running too long in the header when the newest scheduled run is stuck', async () => {
    mount(
      {
        'GET /api/v1/agents/index': () =>
          json({
            agents: AGENTS.map((a) => (a.id === 'a2' ? { ...a, running: true, stuck: true } : a)),
            attention_total: 0,
            chat_enabled: true,
            can_chat: true,
            is_admin: false,
          }),
      },
      '/agents?open=a2',
    )
    await screen.findByRole('heading', { name: 'Pipeline digest' })
    expect(document.querySelector('.actor-header__meta')).toHaveTextContent(/^Running too long/)
    expect(document.querySelector('.actor-header .aura.is-working')).not.toBeNull()
    expect(document.querySelector('.actor-header .aura.is-attention')).toBeNull()
  })

  it('lights the header avatar only for a live agent, never for a draft or one that is unavailable', async () => {
    const first = mount({}, '/agents?open=a2')
    await screen.findByRole('heading', { name: 'Pipeline digest' })
    expect(document.querySelector('.actor-header .aura--glow')).not.toBeNull()
    first.unmount()
    const draft = mount({}, '/agents?open=a5')
    await screen.findByRole('heading', { name: 'Table finder' })
    expect(document.querySelector('.actor-header .aura')).not.toBeNull()
    expect(document.querySelector('.actor-header .aura--glow')).toBeNull()
    draft.unmount()
    mount({}, '/agents?open=a6')
    await screen.findByRole('heading', { name: 'Renewal risk summary' })
    expect(document.querySelector('.actor-header .aura')).not.toBeNull()
    expect(document.querySelector('.actor-header .aura--glow')).toBeNull()
  })
})
