import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import type { AgentIndexRow } from '../../features/agents-list/model'
import { whenShort } from '../../features/agents-list/when'
import { createAppRouter } from '../../router'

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

const PAGE = '/agents'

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
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(
      typeof input === 'string' && input.startsWith('/')
        ? new URL(input, 'http://localhost')
        : input,
      init,
    )
    const url = new URL(req.url)
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

function agent(overrides: Partial<AgentIndexRow>): AgentIndexRow {
  return {
    id: 'a1',
    slug: 'close-checker',
    name: 'Close checker',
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

const AGENTS = [
  agent({}),
  agent({ id: 'a2', name: 'Pipeline digest', slug: 'pipeline-digest', attention: 1, failed: true }),
  agent({ id: 'a3', name: 'Scratch', slug: 'scratch', status: 'draft', ingredients: [] }),
  agent({
    id: 'a4',
    name: 'Partner deal-desk',
    slug: 'partner',
    mine: false,
    editable: false,
    deletable: false,
    ownership: {
      kind: 'shared',
      owner_name: 'Finn Okafor',
      owner_active: true,
      via_groups: ['Finance'],
      via_everyone: false,
    },
  }),
]

const OWN_TEMPLATE = {
  id: 'e1',
  name: 'Close watcher',
  description: 'Flags unreconciled ledger lines at month end and asks the owner what to do.',
  owner_name: 'Dana',
  access: 'in_review',
  waiting_for: ['Sales Ops'],
  used_count: 3,
  source_agent_id: 'a1',
  source_agent_name: 'Close checker',
  pending_review: false,
}

const OWN_DETAIL = {
  ...OWN_TEMPLATE,
  section: 'mine',
  instructions:
    'You check the month-end close.\n\nHow to work:\n1. Confirm the month.\n2. List gaps.\n3. Cite sources.',
  greeting: 'Which month should I check?',
  tone: 'concise',
  category: 'Finance',
  suggested_schedule: {
    cadence: 'cron 0 7 1 * *',
    text: 'Monthly on the 1st at 07:00 UTC',
    prompt: 'Check the close.',
  },
  suggested_data: [{ name: 'Finance ledger', package_id: 'p1' }],
  suggested_data_names: ['Finance ledger'],
  shared_with: [],
  waiting_for: ['Sales Ops'],
  declined_for: [],
  source_agent_state: 'linked',
}

const BUILTIN_DETAIL = {
  id: 'builtin:account-brief',
  name: 'Account brief',
  description: 'Pulls one page',
  owner_name: null,
  access: 'builtin',
  used_count: 0,
  section: 'builtin',
  instructions: 'You prepare a one-page brief on a single customer account.',
  greeting: 'Which account are you meeting with?',
  tone: 'friendly',
  category: 'Customer success',
  suggested_schedule: null,
  suggested_data: [],
}

const TEMPLATE_SECTIONS = [
  {
    key: 'team',
    templates: [
      {
        id: 't1',
        name: 'Revenue digest',
        description: 'Weekly revenue summary',
        owner_name: 'Tomas Berg',
        access: 'everyone',
        used_count: 6,
      },
    ],
  },
  { key: 'mine', templates: [OWN_TEMPLATE] },
  {
    key: 'builtin',
    templates: [
      {
        id: 'builtin:account-brief',
        name: 'Account brief',
        description: 'Pulls one page',
        owner_name: null,
        access: 'builtin',
        used_count: 0,
      },
    ],
  },
]

const ATTENTION_SCHEDULE = {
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
  attention_count: 1,
  attention_run_ids: ['r1'],
  connection_issues: [],
  attention_summary: {
    all_failed: true,
    count: 1,
    last_at: '2026-10-09T08:00:00Z',
    last_status: 'failed',
    last_message: 'The ledger table was not reachable.',
    fix: { kind: 'retry', label: 'Try again — the source is back' },
  },
}

const detailEntry = (entry: string) =>
  /[?&]open=/.test(entry) && !/[?&](schedule|drawer)=/.test(entry)
    ? `${entry}&schedule=none`
    : entry

function mount(overrides: Record<string, Handler> = {}, entry = PAGE, conversation = false) {
  handlers.set('GET /api/v1/agent-schedules', () =>
    json({
      data: [ATTENTION_SCHEDULE],
      attention_total: 1,
      lapsed_connections: [],
      runs_available: true,
    }),
  )
  for (const a of AGENTS) {
    handlers.set(`GET /api/v1/agents/${a.id}/reach`, () =>
      json({
        agent_id: a.id,
        areas: [
          {
            area: 'data',
            open_ended: false,
            hidden_count: 0,
            items: [{ type: 'table', name: 'Finance ledger' }],
          },
        ],
        acts_as_owner: [],
        acts_as_owner_hidden: 0,
      }),
    )
    handlers.set(`GET /api/v1/agents/${a.id}`, () =>
      json({ id: a.id, greeting: null, instructions: 'Check the ledger.' }),
    )
    handlers.set(`GET /api/v1/agents/${a.slug}/runs`, () => json({ data: [], has_more: false }))
  }
  handlers.set('GET /api/v1/agents/index', () =>
    json({
      agents: AGENTS,
      attention_total: 1,
      chat_enabled: true,
      can_chat: true,
      is_admin: false,
    }),
  )
  handlers.set('GET /api/v1/agent-templates', () => json({ sections: [] }))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'dana@example.com', name: 'Dana', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [
      { path: PAGE, spa: true },
      { path: '/agents/schedules', spa: true },
    ],
  }
  const history = createMemoryHistory({
    initialEntries: [conversation ? entry : detailEntry(entry)],
  })
  const router = createAppRouter(bootstrap, api, history)
  return Object.assign(
    render(
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    ),
    { history },
  )
}

describe('AgentsPage', () => {
  it('groups by status alone on request: what needs you first, then the rest unlabelled, drafts last', async () => {
    mount({}, '/agents?group=stage')
    await screen.findByRole('link', { name: /Close checker/ })
    const list = screen
      .getByRole('radiogroup', { name: 'Show agents' })
      .closest('.agents-split__list') as HTMLElement
    expect(
      within(list)
        .getAllByRole('heading', { level: 2 })
        .map((h) => h.textContent),
    ).toEqual(['Failed', 'Drafts'])
    const rest = screen.getByRole('region', { name: 'Other agents' })
    expect(within(rest).getByText('Close checker')).toBeVisible()
    expect(within(rest).getByText('Partner deal-desk')).toBeVisible()
    expect(
      within(screen.getByRole('region', { name: 'Drafts' })).getByText('Scratch'),
    ).toBeVisible()
  })

  it('keeps a digits-only search typed into the address', async () => {
    mount({}, '/agents?q=2025')
    expect(await screen.findByRole('searchbox', { name: 'Search agents' })).toHaveValue('2025')
    fireEvent.click(await screen.findByRole('button', { name: 'Clear search' }))
    expect(await screen.findByRole('link', { name: /Close checker/ })).toBeInTheDocument()
  })

  it('labels only the agents worth noticing, with one status mark and a plain face', async () => {
    document.documentElement.dataset.look = 'next'
    onTestFinished(() => {
      delete document.documentElement.dataset.look
    })
    const { container } = mount()
    await screen.findByRole('link', { name: /Close checker/ })
    const labels = [...container.querySelectorAll('.agents-row .status-mark')].map(
      (e) => e.textContent,
    )
    expect(labels).toEqual(['Failed', 'Draft'])
    expect(container.querySelector('[data-agent-row="a2"] .aura.is-error')).toBeNull()
    expect(container.querySelectorAll('[data-agent-row="a2"] .status-mark')).toHaveLength(1)
  })

  it('narrows the list with the Owner filter, and the Needs you view on its own', async () => {
    mount({}, '/agents?owner=Shared%20with%20me')
    await screen.findByRole('link', { name: /Partner deal-desk/ })
    await waitFor(() => expect(screen.queryByRole('link', { name: /Pipeline digest/ })).toBeNull())
    expect(screen.getByRole('link', { name: /Partner deal-desk/ })).toBeInTheDocument()
    cleanup()
    mount({}, '/agents?view=needs_you')
    expect(await screen.findByRole('link', { name: /Pipeline digest/ })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Partner deal-desk/ })).toBeNull()
  })

  it('counts agents on the Needs you pill, the same as the Status filter', async () => {
    const extra = [
      agent({ id: 'a5', name: 'Close prep', slug: 'close-prep', attention: 2, asking: 2 }),
      agent({ id: 'a6', name: 'Run-now check', slug: 'run-now', failed: true }),
    ]
    const index = {
      'GET /api/v1/agents/index': () =>
        json({
          agents: [...AGENTS, ...extra],
          attention_total: 3,
          chat_enabled: true,
          can_chat: true,
          is_admin: false,
        }),
    }
    const shown = (container: HTMLElement) =>
      [...container.querySelectorAll<HTMLElement>('[data-agent-row]')].map(
        (r) => r.dataset.agentRow,
      )
    const grouped = mount(index, '/agents?group=stage')
    await screen.findByRole('link', { name: /Close checker/ })
    expect(screen.getByRole('radio', { name: /^Needs you/ })).toHaveTextContent('3')
    expect(screen.getByRole('region', { name: 'Needs you' })).toHaveTextContent('Close prep')
    const failed = screen.getByRole('region', { name: 'Failed' })
    expect(failed).toHaveTextContent('Pipeline digest')
    expect(failed).toHaveTextContent('Run-now check')
    grouped.unmount()
    const filtered = mount(index, '/agents?status=Needs%20you')
    await screen.findByRole('link', { name: /Close prep/ })
    expect(shown(filtered.container)).toEqual(['a5', 'a2', 'a6'])
    filtered.unmount()
    const pill = mount(index, '/agents?view=needs_you')
    await screen.findByRole('link', { name: /Close prep/ })
    expect(shown(pill.container)).toEqual(['a5', 'a2', 'a6'])
  })

  it('opens a deep-linked agent in its conversation beside the list', async () => {
    mount({}, '/agents?open=a2&session=old-1', true)
    const frame = await screen.findByTitle('Conversation with Pipeline digest')
    expect(frame).toHaveAttribute('src', '/chat?agent=a2&session=old-1&embedded=1')
    expect(screen.getByRole('link', { name: /Partner deal-desk/ })).toBeInTheDocument()
  })

  it('opens the agent panel when the conversation asks for it', async () => {
    mount({}, '/agents?open=a2', true)
    const frame = (await screen.findByTitle(
      'Conversation with Pipeline digest',
    )) as HTMLIFrameElement
    expect(screen.queryByRole('radio', { name: /Files/ })).toBeNull()
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'agnes:agent-panel', open: 'toggle' },
          origin: window.location.origin,
          source: frame.contentWindow,
        }),
      )
    })
    expect(await screen.findByRole('radio', { name: /Files/ })).toBeInTheDocument()
  })

  it('selects a deep-linked run and sends it to the conversation once it is ready', async () => {
    const run = {
      id: 'r1',
      status: 'succeeded',
      started_at: '2026-10-09T08:00:00Z',
      summary: 'Pipeline is healthy.',
      trigger_ref: 's1',
    }
    mount(
      { 'GET /api/v1/agents/pipeline-digest/runs': () => json({ data: [run], has_more: false }) },
      '/agents?open=a2&run=r1',
      true,
    )
    const frame = (await screen.findByTitle(
      'Conversation with Pipeline digest',
    )) as HTMLIFrameElement
    const post = vi.spyOn(frame.contentWindow!, 'postMessage')
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'agnes:agent-panel-ready' },
          origin: window.location.origin,
          source: frame.contentWindow,
        }),
      )
    })
    expect(post).toHaveBeenCalledWith(
      { type: 'agnes:show-run', runId: 'r1' },
      window.location.origin,
    )
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'agnes:agent-panel', open: true },
          origin: window.location.origin,
          source: frame.contentWindow,
        }),
      )
    })
    const row = await screen.findByRole('option', { name: /Pipeline is healthy/ })
    expect(row).toHaveAttribute('aria-selected', 'true')
  })

  it('sends a clicked run to a conversation that never said it was ready', async () => {
    const run = {
      id: 'r1',
      status: 'succeeded',
      started_at: '2026-10-09T08:00:00Z',
      summary: 'Pipeline is healthy.',
      trigger_ref: 's1',
    }
    mount(
      { 'GET /api/v1/agents/pipeline-digest/runs': () => json({ data: [run], has_more: false }) },
      '/agents?open=a2',
      true,
    )
    const frame = (await screen.findByTitle(
      'Conversation with Pipeline digest',
    )) as HTMLIFrameElement
    const post = vi.spyOn(frame.contentWindow!, 'postMessage')
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'agnes:agent-panel', open: true },
          origin: window.location.origin,
          source: frame.contentWindow,
        }),
      )
    })
    await userEvent.click(await screen.findByRole('option', { name: /Pipeline is healthy/ }))
    expect(post).toHaveBeenCalledWith(
      { type: 'agnes:show-run', runId: 'r1' },
      window.location.origin,
    )
  })

  it('hands focus back into the conversation when the panel closes', async () => {
    mount({}, '/agents?open=a2', true)
    const frame = (await screen.findByTitle(
      'Conversation with Pipeline digest',
    )) as HTMLIFrameElement
    const post = vi.spyOn(frame.contentWindow!, 'postMessage')
    const fromFrame = (data: Record<string, unknown>) =>
      act(() => {
        window.dispatchEvent(
          new MessageEvent('message', {
            data,
            origin: window.location.origin,
            source: frame.contentWindow,
          }),
        )
      })
    fromFrame({ type: 'agnes:agent-panel-ready' })
    fromFrame({ type: 'agnes:agent-panel', open: true })
    frame.focus()
    fromFrame({ type: 'agnes:agent-panel', open: false })
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        { type: 'agnes:agent-panel-focus' },
        window.location.origin,
      ),
    )
  })

  it('hands focus back once the closing panel returns it to the conversation', async () => {
    mount({}, '/agents?open=a2', true)
    const frame = (await screen.findByTitle(
      'Conversation with Pipeline digest',
    )) as HTMLIFrameElement
    const post = vi.spyOn(frame.contentWindow!, 'postMessage')
    const fromFrame = (data: Record<string, unknown>) =>
      act(() => {
        window.dispatchEvent(
          new MessageEvent('message', {
            data,
            origin: window.location.origin,
            source: frame.contentWindow,
          }),
        )
      })
    fromFrame({ type: 'agnes:agent-panel-ready' })
    fromFrame({ type: 'agnes:agent-panel', open: true })
    const inPanel = document.createElement('button')
    document.body.append(inPanel)
    inPanel.focus()
    fromFrame({ type: 'agnes:agent-panel', open: false })
    expect(post).not.toHaveBeenCalledWith({ type: 'agnes:agent-panel-focus' }, expect.anything())
    inPanel.remove()
    act(() => frame.focus())
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        { type: 'agnes:agent-panel-focus' },
        window.location.origin,
      ),
    )
  })

  it('selects an agent on a row click instead of leaving the page', async () => {
    mount({}, PAGE, true)
    await userEvent.click(await screen.findByRole('link', { name: /Partner deal-desk/ }))
    expect(await screen.findByTitle('Conversation with Partner deal-desk')).toHaveAttribute(
      'src',
      '/chat?agent=a4&embedded=1',
    )
  })

  it('loads the picked agent in the conversation frame', async () => {
    mount({}, '/agents?open=a2', true)
    const frame = (await screen.findByTitle(
      'Conversation with Pipeline digest',
    )) as HTMLIFrameElement
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'agnes:agent-panel-ready' },
          origin: window.location.origin,
          source: frame.contentWindow,
        }),
      )
    })
    await userEvent.click(await screen.findByRole('link', { name: /Partner deal-desk/ }))
    const next = (await screen.findByTitle(
      'Conversation with Partner deal-desk',
    )) as HTMLIFrameElement
    await waitFor(() => expect(new URL(next.src).searchParams.get('agent')).toBe('a4'))
  })

  it('keeps the open conversation when the list tab changes', async () => {
    mount({}, '/agents?open=a2', true)
    await screen.findByTitle('Conversation with Pipeline digest')
    await userEvent.click(screen.getByRole('radio', { name: 'Scheduled' }))
    await waitFor(() => expect(screen.getByRole('radio', { name: 'Scheduled' })).toBeChecked())
    expect(screen.getByTitle('Conversation with Pipeline digest')).toBeInTheDocument()
  })

  it('links what the agent works with, files apart from data, and a connection to its fix', async () => {
    mount(
      {
        'GET /api/v1/agents/a2/reach': () =>
          json({
            agent_id: 'a2',
            owner_name: 'Dana Novak',
            areas: [
              {
                area: 'data',
                open_ended: false,
                hidden_count: 1,
                hidden_label: '1 collection you can’t see',
                hidden: [{ type: 'collection', count: 1, label: '1 collection you can’t see' }],
                items: [
                  {
                    type: 'data_package',
                    id: 'p1',
                    name: 'Finance ledger',
                    href: '/catalog/p/ledger',
                  },
                  { type: 'collection', id: 'c1', name: 'Close checklist', href: '/library/close' },
                ],
              },
              {
                area: 'connections',
                open_ended: false,
                hidden_count: 0,
                items: [
                  {
                    type: 'connection',
                    id: 's1',
                    name: 'Keboola',
                    href: '/connections/s1',
                    state: 'not_connected',
                    fix_href: '/me/connections?source=s1',
                  },
                ],
              },
            ],
            acts_as_owner: [],
            acts_as_owner_hidden: 0,
          }),
      },
      '/agents?open=a2',
    )
    const data = await screen.findByRole('definition', { name: 'Data packages' })
    expect(within(data).getByRole('link', { name: 'Finance ledger' })).toHaveAttribute(
      'href',
      '/catalog/p/ledger',
    )
    const files = screen.getByRole('definition', { name: 'Files' })
    expect(within(files).getByRole('link', { name: 'Close checklist' })).toHaveAttribute(
      'href',
      '/library/close',
    )
    expect(within(files).getByText('1 collection you can’t see')).toBeInTheDocument()
    expect(
      within(screen.getByRole('definition', { name: 'Connections' })).getByRole('link', {
        name: /Keboola: Not connected for you/,
      }),
    ).toHaveAttribute('href', '/me/connections?source=s1')
  })

  it('offers Edit on a draft instead of a chat', async () => {
    mount({}, '/agents?open=a3')
    await screen.findByRole('heading', { name: 'Scratch' })
    expect(screen.getByRole('link', { name: 'Edit' })).toHaveAttribute(
      'href',
      '/agents/build?open=a3',
    )
    expect(screen.queryByRole('link', { name: 'Start a conversation' })).toBeNull()
  })

  it('leads with what needs fixing, and fixes it from there', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const calls: string[] = []
    const handled = () => calls.includes('dismiss')
    mount(
      {
        'GET /api/v1/agents/index': () =>
          json({
            agents: AGENTS.map((a) =>
              a.id === 'a2' && handled() ? { ...a, attention: 0, failed: false } : a,
            ),
            attention_total: handled() ? 0 : 1,
            chat_enabled: true,
            can_chat: true,
            is_admin: false,
          }),
        'GET /api/v1/agent-schedules': () =>
          json({
            data: [
              handled()
                ? { ...ATTENTION_SCHEDULE, attention_count: 0, attention_summary: null }
                : ATTENTION_SCHEDULE,
            ],
            attention_total: handled() ? 0 : 1,
            lapsed_connections: [],
            runs_available: true,
          }),
        'POST /api/v1/agents/pipeline-digest/schedules/s1/runs': () => {
          calls.push('retry')
          return json({ job_id: 'j1', run_id: 'r2' })
        },
        'POST /api/v1/agent-runs/attention/acknowledge': () => {
          calls.push('dismiss')
          return json({ acknowledged: 1 })
        },
      },
      '/agents?open=a2',
    )
    await screen.findByText(/failed$/)
    const item = document.querySelector('.note__item') as HTMLElement
    expect(item).toHaveTextContent('Monday digest failed')
    expect(item).toHaveTextContent('The ledger table was not reachable.')
    await userEvent.click(within(item).getByRole('button', { name: 'Try again' }))
    const dismiss = screen.getByRole('button', { name: 'Mark “Monday digest” as handled' })
    await userEvent.dblClick(dismiss)
    vi.advanceTimersByTime(8000)
    await waitFor(() => expect(calls).toEqual(['retry', 'dismiss']))
    expect(document.querySelector('.note__item')).toBeNull()
    await new Promise((r) => setTimeout(r, 50))
    expect(document.querySelector('.note__item')).toBeNull()
  })

  it('shows a schedule again when it fails anew after a dismiss', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    let failedAgain = false
    mount(
      {
        'GET /api/v1/agent-schedules': () =>
          json({
            data: [
              failedAgain
                ? {
                    ...ATTENTION_SCHEDULE,
                    attention_summary: {
                      ...ATTENTION_SCHEDULE.attention_summary,
                      last_at: '2026-10-10T08:00:00Z',
                    },
                  }
                : ATTENTION_SCHEDULE,
            ],
            attention_total: 1,
            lapsed_connections: [],
            runs_available: true,
          }),
        'POST /api/v1/agent-runs/attention/acknowledge': () => {
          failedAgain = true
          return json({ acknowledged: 1 })
        },
      },
      '/agents?open=a2',
    )
    await screen.findByText(/failed$/)
    await userEvent.click(screen.getByRole('button', { name: 'Mark “Monday digest” as handled' }))
    vi.advanceTimersByTime(8000)
    await waitFor(() =>
      expect(document.querySelector('.note__item')).toHaveTextContent('Monday digest failed'),
    )
  })

  it('brings a dismissed problem back when the server refuses it', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const toast = toastMock
    mount(
      {
        'POST /api/v1/agent-runs/attention/acknowledge': () => json({ detail: 'nope' }, 500),
      },
      '/agents?open=a2',
    )
    await screen.findByText(/failed$/)
    await userEvent.click(screen.getByRole('button', { name: 'Mark “Monday digest” as handled' }))
    vi.advanceTimersByTime(8000)
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(
        expect.stringMatching(/^Could not mark “Monday digest” as handled/),
        'error',
      ),
    )
    expect(document.querySelector('.note__item')).toHaveTextContent('Monday digest failed')
  })

  it('shows a run in progress beside a more urgent status', async () => {
    mount(
      {
        'GET /api/v1/agents/index': () =>
          json({
            agents: AGENTS.map((a) => (a.id === 'a2' ? { ...a, running: true, failed: true } : a)),
            attention_total: 1,
            chat_enabled: true,
            can_chat: true,
            is_admin: false,
          }),
      },
      '/agents?open=a2',
    )
    await screen.findByRole('heading', { name: 'Pipeline digest' })
    await waitFor(() =>
      expect(document.querySelector('.actor-header__meta')).toHaveTextContent(/^Failed · Running/),
    )
    expect(document.querySelector('[data-agent-row="a2"] .status-mark')).toHaveTextContent(
      /^Failed$/,
    )
  })

  it('opens the schedule a link points at once its schedules arrive', async () => {
    const { container } = mount({}, '/agents?open=a2&schedule=s1')
    await waitFor(() =>
      expect(
        container.querySelector('[data-activity-id="s1"] [aria-expanded="true"]'),
      ).not.toBeNull(),
    )
  })

  it('opens the exact run behind a problem', async () => {
    const run = {
      id: 'r1',
      agent_id: 'a2',
      status: 'failed',
      trigger_kind: 'schedule',
      trigger_ref: 's1',
      started_at: '2026-10-09T08:00:00Z',
      error_message: 'engine turn failed: 503: kai_integration_not_configured',
      session_id: null,
      can_cancel: false,
      needs_attention: true,
      asks_owner: false,
      content_withheld: false,
      usage: {},
    }
    mount(
      {
        'GET /api/v1/agent-schedules': () =>
          json({
            data: [
              {
                ...ATTENTION_SCHEDULE,
                connection_issues: [
                  { id: 'c1', kind: 'missing', name: 'Keboola', href: '/connections/keboola' },
                ],
                attention_summary: {
                  ...ATTENTION_SCHEDULE.attention_summary,
                  last_message: run.error_message,
                  fix: { kind: 'agent', label: 'See runs' },
                },
              },
            ],
            attention_total: 1,
            lapsed_connections: [],
            runs_available: true,
          }),
        'GET /api/v1/agents/pipeline-digest/runs/r1': () => json(run),
        'GET /api/v1/agents/pipeline-digest/runs': () =>
          json({ data: [{ ...run, id: 'r0' }, run], has_more: false }),
      },
      '/agents?open=a2',
    )
    const item = await screen.findByText(/isn't set up on this workspace/)
    expect(screen.queryByRole('link', { name: 'Connect Keboola' })).toBeNull()
    expect(item).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'See run' }))
    expect(await screen.findByText(/Failed · Run 2 of 3/)).toBeInTheDocument()
    expect(screen.getByText('Details')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Connect Keboola' })).toBeNull()
  })

  it('opens a run beside the agent and stops it while it runs', async () => {
    const stopped: string[] = []
    mount(
      {
        'GET /api/v1/agents/close-checker/runs': () =>
          json({
            data: [
              {
                id: 'r9',
                agent_id: 'a1',
                status: 'running',
                trigger_kind: 'schedule',
                started_at: new Date().toISOString(),
                can_cancel: true,
                needs_attention: false,
                asks_owner: false,
                content_withheld: false,
                usage: {},
              },
            ],
            has_more: false,
          }),
        'POST /api/v1/agent-runs/r9/cancel': () => {
          stopped.push('r9')
          return json({ run_id: 'r9', status: 'requested' })
        },
      },
      '/agents?open=a1',
    )
    await userEvent.click(await screen.findByRole('button', { name: 'History' }))
    await userEvent.click(await screen.findByRole('button', { name: /^Running/ }))
    expect(await screen.findByRole('heading', { name: 'Conversation' })).toBeInTheDocument()
    await userEvent.click(await screen.findByRole('button', { name: 'Stop' }))
    expect(stopped).toEqual([])
    expect(await screen.findByText('It ends at its next safe point.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Stop run' }))
    await waitFor(() => expect(stopped).toEqual(['r9']))
  })

  it('opens a schedule that needs you with its runs, and a run beside the agent with its conversation', async () => {
    const run = {
      id: 'r1',
      agent_id: 'a2',
      status: 'failed',
      trigger_kind: 'schedule',
      trigger_ref: 's1',
      started_at: '2026-10-09T08:00:00Z',
      error_message: 'The ledger table was not reachable.',
      session_id: 'chat-1',
      can_cancel: false,
      needs_attention: true,
      asks_owner: false,
      content_withheld: false,
      usage: {},
    }
    mount(
      {
        'GET /api/v1/agents/pipeline-digest/runs': () => json({ data: [run], has_more: false }),
        'GET /api/v1/agents/pipeline-digest/runs/r1/transcript': () =>
          json({
            run_id: 'r1',
            status: 'failed',
            complete: true,
            scope: 'turn',
            history: 'exact',
            messages: [
              {
                id: 'm1',
                role: 'user',
                parts: [{ type: 'text', text: 'Summarise the pipeline.' }],
                parts_omitted: 0,
              },
              {
                id: 'm2',
                role: 'assistant',
                parts: [{ type: 'text', text: 'I could not reach the ledger.' }],
                parts_omitted: 0,
              },
            ],
            purchases: [],
          }),
      },
      '/agents?open=a2',
    )
    await userEvent.click(
      await screen.findByRole('button', { name: /Monday digest/, expanded: false }),
    )
    await userEvent.click(await screen.findByRole('button', { name: /^Failed, .*/ }))
    expect(await screen.findByText('Summarise the pipeline.')).toBeInTheDocument()
    expect(screen.getByText('I could not reach the ledger.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Continue in chat' })).toHaveAttribute(
      'href',
      '/chat?session=chat-1',
    )
  })

  it('opens a template that is not yours on its own page in the Templates view', async () => {
    mount(
      {
        'GET /api/v1/agent-templates': () => json({ sections: TEMPLATE_SECTIONS }),
        'GET /api/v1/agent-templates/builtin%3Aaccount-brief': () => json(BUILTIN_DETAIL),
      },
      '/agents?view=templates&tpl=builtin:account-brief',
    )
    const page = await screen.findByRole('article', { name: 'Account brief' })
    expect(screen.queryByRole('dialog', { name: 'New agent' })).toBeNull()
    expect(await within(page).findByRole('link', { name: 'Use template' })).toHaveAttribute(
      'href',
      '/agents/build?template=builtin%3Aaccount-brief',
    )
    expect(within(page).getByText('From Agnes')).toBeInTheDocument()
    expect(
      within(page).getByText('Which account are you meeting with?', { exact: false }),
    ).toBeInTheDocument()
    expect(within(page).getByText('Customer success')).toBeInTheDocument()
    expect(within(page).queryByRole('button', { name: 'Edit template' })).toBeNull()
    const views = screen.getByRole('radiogroup', { name: 'Show agents' })
    expect(within(views).getByRole('radio', { name: 'Templates' })).toBeChecked()
  })

  it('opens a shared template link even when it is not in your list yet', async () => {
    mount(
      {
        'GET /api/v1/agent-templates': () => json({ sections: TEMPLATE_SECTIONS }),
        'GET /api/v1/agent-templates/e77': () =>
          json({
            ...BUILTIN_DETAIL,
            id: 'e77',
            name: 'Pipeline review',
            section: 'team',
            owner_name: 'Finn Okafor',
            access: 'groups',
          }),
      },
      '/agents?view=templates&tpl=e77',
    )
    const page = await screen.findByRole('article', { name: 'Pipeline review' })
    expect(within(page).getByText('Made by Finn Okafor')).toBeInTheDocument()
  })

  it('says so when a template link points at a template you cannot open', async () => {
    const { history } = mount(
      {
        'GET /api/v1/agent-templates': () => json({ sections: TEMPLATE_SECTIONS }),
        'GET /api/v1/agent-templates/gone': () =>
          json({ detail: { code: 'template_not_found', message: 'Template not found' } }, 404),
      },
      '/agents?view=templates&tpl=gone',
    )
    await waitFor(() =>
      expect(toastMock).toHaveBeenCalledWith(
        "We couldn't find that template. It may have been deleted or not shared with you.",
      ),
    )
    await waitFor(() => expect(history.location.search).not.toContain('tpl='))
  })

  it('lists every template you can use in the Templates view, yours first', async () => {
    mount(
      {
        'GET /api/v1/agent-templates': () => json({ sections: TEMPLATE_SECTIONS }),
        'GET /api/v1/agent-templates/e1': () => json(OWN_DETAIL),
      },
      '/agents?view=templates&tpl=e1',
    )
    expect(
      await screen.findByRole('heading', { name: 'Close watcher', level: 2 }),
    ).toBeInTheDocument()
    const list = screen.getByRole('region', { name: 'Yours' }).parentElement!
    expect(
      within(list)
        .getAllByRole('region')
        .map((r) => r.getAttribute('aria-label')),
    ).toEqual(['Yours', 'From your team', 'From Agnes'])
    const yours = screen.getByRole('region', { name: 'Yours' })
    expect(within(yours).getByText('Private')).toBeInTheDocument()
    expect(within(yours).getByText('Waiting for approval: Sales Ops')).toBeInTheDocument()
    expect(
      within(screen.getByRole('region', { name: 'From your team' })).getByText('Used by 6'),
    ).toBeInTheDocument()
    const page = screen.getByRole('article', { name: 'Close watcher' })
    expect(within(page).getByText('Made by you · Used by 3')).toBeInTheDocument()
    expect(within(page).getByText('Sales Ops', { selector: 'dd *, dd' })).toBeInTheDocument()
    expect(within(page).getByText('Monthly on the 1st at 07:00 UTC')).toBeInTheDocument()
    expect(within(page).getByText('Finance ledger')).toBeInTheDocument()
    expect(within(page).getByText('“Which month should I check?”')).toBeInTheDocument()
    expect(within(page).getByRole('button', { name: 'Edit template' })).toBeInTheDocument()
  })

  it('filters the Templates view by category', async () => {
    mount(
      {
        'GET /api/v1/agent-templates': () =>
          json({
            sections: TEMPLATE_SECTIONS.map((section) => ({
              ...section,
              templates: section.templates.map((t) => ({
                ...t,
                category: t.id === 't1' ? 'Finance' : 'Sales',
              })),
            })),
            categories: ['Finance', 'Sales'],
          }),
        'GET /api/v1/agent-templates/t1': () =>
          json({ ...BUILTIN_DETAIL, id: 't1', name: 'Revenue digest', section: 'team' }),
      },
      '/agents?view=templates&category=Finance',
    )
    expect(await screen.findByRole('region', { name: 'From your team' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Yours' })).toBeNull()
    expect(screen.queryByRole('region', { name: 'From Agnes' })).toBeNull()
    expect(
      screen.getByRole('button', { name: /Edit filter — Category: Finance/ }),
    ).toBeInTheDocument()
  })

  it('shows Templates as a view next to the agent views', async () => {
    const { history } = mount({
      'GET /api/v1/agent-templates': () => json({ sections: TEMPLATE_SECTIONS }),
    })
    await screen.findAllByText('Close checker')
    const views = screen.getByRole('radiogroup', { name: 'Show agents' })
    expect(
      within(views)
        .getAllByRole('radio')
        .map((r) => r.textContent),
    ).toEqual(['All', 'Needs you1', 'Scheduled', 'Templates'])
    await userEvent.click(within(views).getByRole('radio', { name: 'Templates' }))
    await waitFor(() => expect(history.location.search).toContain('view=templates'))
  })

  it('closes the gallery when Browse all templates opens the Templates view', async () => {
    const { history } = mount({
      'GET /api/v1/agent-templates': () => json({ sections: TEMPLATE_SECTIONS }),
    })
    await screen.findAllByText('Close checker')
    await userEvent.click(screen.getByRole('button', { name: 'New agent' }))
    const dialog = await screen.findByRole('dialog', { name: 'New agent' })
    await userEvent.click(within(dialog).getByRole('link', { name: 'Browse all templates (3)' }))
    await waitFor(() => expect(history.location.search).toContain('view=templates'))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'New agent' })).toBeNull())
  })

  it('opens the gallery from New agent with templates by group, and Start blank in one click', async () => {
    mount({
      'GET /api/v1/agent-templates': () => json({ sections: TEMPLATE_SECTIONS }),
      'GET /api/v1/agent-templates/t1': () =>
        json({
          ...BUILTIN_DETAIL,
          id: 't1',
          name: 'Revenue digest',
          section: 'team',
          greeting: 'Ready for the revenue digest.',
        }),
    })
    await screen.findAllByText('Close checker')
    await userEvent.click(screen.getByRole('button', { name: 'New agent' }))
    const dialog = await screen.findByRole('dialog', { name: 'New agent' })
    expect(within(dialog).getByLabelText('Describe the job')).not.toHaveFocus()
    expect(
      within(dialog)
        .getAllByRole('group')
        .map((g) => g.getAttribute('aria-label')),
    ).toEqual(['Yours', 'From your team', 'From Agnes'])
    const team = within(dialog).getByRole('option', { name: /Revenue digest/ })
    expect(team).toHaveTextContent('Weekly revenue summary')
    expect(team).toHaveTextContent('Used by 6')
    expect(within(dialog).getByRole('option', { name: /Close watcher/ })).toHaveTextContent(
      'Used by 3',
    )
    expect(within(dialog).getByRole('option', { name: /Account brief/ })).not.toHaveTextContent(
      'Agnes',
    )
    expect(within(dialog).queryByRole('link', { name: 'Use template' })).toBeNull()
    expect(within(dialog).getByRole('link', { name: 'Browse all templates (3)' })).toHaveAttribute(
      'href',
      '/agents?view=templates',
    )
    expect(within(dialog).getByRole('link', { name: 'Start blank' })).toHaveAttribute(
      'href',
      '/agents/build?new=1',
    )

    await userEvent.click(team)
    expect(team).toHaveAttribute('aria-selected', 'true')
    expect(await within(dialog).findByText('“Ready for the revenue digest.”')).toBeInTheDocument()
    expect(within(dialog).getByText('Made by Tomas Berg · Used by 6')).toBeInTheDocument()
    expect(within(dialog).getByRole('heading', { name: 'Instructions' })).toBeInTheDocument()
    expect(within(dialog).getByRole('link', { name: 'Use template' })).toHaveAttribute(
      'href',
      '/agents/build?template=t1',
    )
  })

  it('drafts an agent from a described job in the gallery', async () => {
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign, replace: vi.fn() })
    mount()
    await screen.findAllByText('Close checker')
    await userEvent.click(screen.getByRole('button', { name: 'New agent' }))
    const dialog = await screen.findByRole('dialog', { name: 'New agent' })
    expect(within(dialog).getByRole('link', { name: 'Start blank' })).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Build it' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    await userEvent.type(within(dialog).getByLabelText('Describe the job'), 'List stale deals')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Build it' }))
    expect(assign).toHaveBeenCalledWith('/agents/build?new=1')
    expect(sessionStorage.getItem('agnes.agentBuilder.brief')).toBe('List stale deals')
  })

  it('opens the gallery from a from_template link', async () => {
    mount({}, '/agents?from_template=1')
    expect(await screen.findByRole('dialog', { name: 'New agent' })).toBeInTheDocument()
  })

  const ownTemplate = (calls: string[]) => {
    let sections = TEMPLATE_SECTIONS
    mount(
      {
        'GET /api/v1/agent-templates': () => json({ sections }),
        'GET /api/v1/agent-templates/e1': () => json(OWN_DETAIL),
        'PATCH /api/v1/agent-templates/e1': async (req) => {
          calls.push(`edit ${JSON.stringify(await req.json())}`)
          return json({ ...OWN_TEMPLATE, name: 'Close watcher v2' })
        },
        'POST /api/v1/agent-templates/e1/update-from-agent': () => {
          calls.push('update')
          return json({ ...OWN_TEMPLATE, pending_review: false })
        },
        'DELETE /api/v1/agent-templates/e1': () => {
          calls.push('delete')
          sections = TEMPLATE_SECTIONS.map((section) =>
            section.key === 'mine' ? { ...section, templates: [] } : section,
          )
          return new Response(null, { status: 204 })
        },
      },
      '/agents?view=templates&tpl=e1',
    )
    return screen.findByRole('article', { name: 'Close watcher' })
  }

  it('edits your own template', async () => {
    const calls: string[] = []
    const page = await ownTemplate(calls)
    expect(within(page).getByText('Close checker')).toBeInTheDocument()
    await userEvent.click(within(page).getByRole('button', { name: 'Edit template' }))
    const edit = await screen.findByRole('dialog', { name: 'Edit template' })
    expect(within(edit).getByLabelText('Instructions')).toHaveValue(OWN_DETAIL.instructions)
    const name = within(edit).getByLabelText('Name')
    await userEvent.clear(name)
    await userEvent.type(name, 'Close watcher v2')
    const greeting = within(edit).getByLabelText('Greeting')
    await userEvent.clear(greeting)
    await userEvent.type(greeting, 'Which month?')
    await userEvent.click(within(edit).getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(calls).toEqual([
        `edit ${JSON.stringify({ name: 'Close watcher v2', greeting: 'Which month?' })}`,
      ]),
    )
  })

  it('updates your own template from its agent', async () => {
    const calls: string[] = []
    const page = await ownTemplate(calls)
    await userEvent.click(within(page).getByRole('button', { name: 'Update from agent' }))
    const confirm = await screen.findByRole('dialog', {
      name: 'Update “Close watcher” from “Close checker”?',
    })
    await userEvent.click(within(confirm).getByRole('button', { name: 'Update template' }))
    await waitFor(() => expect(calls).toEqual(['update']))
  })

  it('deletes your own template', async () => {
    const calls: string[] = []
    await ownTemplate(calls)
    await userEvent.click(screen.getByRole('button', { name: 'More actions for Close watcher' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }))
    const del = await screen.findByRole('dialog', { name: 'Delete “Close watcher”?' })
    expect(del).toHaveTextContent(
      'It was used 3 times. Agents already made from it keep working and don’t change.',
    )
    await userEvent.click(within(del).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(calls).toEqual(['delete']))
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Yours' })).toBeNull())
  })

  it('lets you choose another of your agents when the one it came from is gone', async () => {
    const bodies: unknown[] = []
    mount(
      {
        'GET /api/v1/agent-templates': () => json({ sections: TEMPLATE_SECTIONS }),
        'GET /api/v1/agent-templates/e1': () =>
          json({
            ...OWN_DETAIL,
            source_agent_id: null,
            source_agent_name: null,
            source_agent_state: 'gone',
          }),
        'POST /api/v1/agent-templates/e1/update-from-agent': async (req) => {
          bodies.push(await req.json())
          return json({
            ...OWN_TEMPLATE,
            source_agent_id: 'a1',
            source_agent_name: 'Close checker',
          })
        },
      },
      '/agents?view=templates&tpl=e1',
    )
    const page = await screen.findByRole('article', { name: 'Close watcher' })
    expect(within(page).getByText('The agent it came from was deleted')).toBeInTheDocument()
    await userEvent.click(within(page).getByRole('button', { name: 'Choose an agent…' }))
    const dialog = await screen.findByRole('dialog', {
      name: 'Update “Close watcher” from one of your agents',
    })
    expect(within(dialog).getByRole('button', { name: 'Update template' })).toBeDisabled()
    await userEvent.click(within(dialog).getByRole('combobox', { name: 'Agent' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Close checker' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Update template' }))
    await waitFor(() => expect(bodies).toEqual([{ agent_id: 'a1' }]))
  })

  it('shares a template through the same approval as agents', async () => {
    mount(
      {
        'GET /api/v1/agent-templates': () =>
          json({ sections: TEMPLATE_SECTIONS, share_approval_required: true }),
        'GET /api/v1/agent-templates/e1': () => json(OWN_DETAIL),
        'GET /api/sharing/groups': () =>
          json([{ id: 'g_sales', name: 'Sales Ops', is_everyone: false }]),
        'GET /api/sharing/store_entity/e1': () =>
          json({
            resource_type: 'store_entity',
            resource_id: 'e1',
            visibility: 'private',
            group_ids: [],
            pending_group_ids: ['g_sales'],
            declined: [],
          }),
      },
      '/agents?view=templates&tpl=e1',
    )
    const page = await screen.findByRole('article', { name: 'Close watcher' })
    await userEvent.click(within(page).getByRole('button', { name: 'Share…' }))
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText('Sales Ops')).toBeInTheDocument()
    expect(within(dialog).getAllByText('Waiting for approval').length).toBeGreaterThan(0)
    expect(
      within(dialog).getByText(
        'Members can start their own agent from it. Their agents don’t change when you edit the template.',
      ),
    ).toBeInTheDocument()
  })

  it('opens Share on a draft without publishing it, and marks it ready only on save', async () => {
    const calls: string[] = []
    mount(
      {
        'GET /api/sharing/groups': () =>
          json([{ id: 'g_fin', name: 'Finance', is_everyone: false }]),
        'GET /api/sharing/agent/a3': () =>
          json({ resource_type: 'agent', resource_id: 'a3', visibility: 'private' }),
        'PUT /api/v1/agents/a3': async (req) => {
          calls.push(`ready ${JSON.stringify(await req.json())}`)
          return json({ id: 'a3', status: 'ready' })
        },
        'PUT /api/sharing/agent/a3': async (req) => {
          calls.push(`share ${JSON.stringify((await req.json()).group_ids)}`)
          return json({ resource_type: 'agent', resource_id: 'a3', group_ids: ['g_fin'] })
        },
      },
      '/agents?open=a3',
    )
    await screen.findByRole('heading', { name: 'Scratch' })
    const openShare = async () => {
      await userEvent.click(screen.getByRole('button', { name: 'Actions for Scratch' }))
      await userEvent.click(await screen.findByRole('menuitem', { name: 'Share…' }))
      return screen.findByRole('dialog')
    }
    let dialog = await openShare()
    expect(
      await within(dialog).findByText('Saving shares it and marks it ready.'),
    ).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(calls).toEqual([])

    dialog = await openShare()
    await userEvent.click(await within(dialog).findByRole('combobox'))
    await userEvent.click(await screen.findByRole('option', { name: 'Finance' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Send request' }))
    await waitFor(() => expect(calls).toEqual(['ready {"status":"ready"}', 'share ["g_fin"]']))
  })

  it('saves an owned agent as a template and opens it in Templates', async () => {
    const bodies: unknown[] = []
    mount(
      {
        'POST /api/v1/agents/a1/template': async (req) => {
          bodies.push(await req.json())
          return json(
            {
              id: 'e9',
              name: 'Close checker',
              description: null,
              owner_name: 'Dana',
              access: 'private',
              used_count: 0,
            },
            201,
          )
        },
      },
      '/agents?open=a1',
    )
    await screen.findByRole('heading', { name: 'Close checker' })
    await userEvent.click(screen.getByRole('button', { name: 'Actions for Close checker' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Save as template…' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Save template' }))
    await waitFor(() =>
      expect(bodies).toEqual([
        expect.objectContaining({ name: 'Close checker', access: 'private' }),
      ]),
    )
  })

  it("offers Start a conversation, then Edit, sharing and delete in an owned agent's menu", async () => {
    mount({}, '/agents?open=a1')
    await screen.findByRole('heading', { name: 'Close checker' })
    expect(screen.getByRole('link', { name: 'Start a conversation' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Edit' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Actions for Close checker' }))
    const menu = await screen.findByRole('menu')
    expect(within(menu).getByRole('menuitem', { name: 'Edit' })).toHaveAttribute(
      'href',
      '/agents/build?open=a1',
    )
    expect(within(menu).queryByRole('menuitem', { name: 'Open builder' })).toBeNull()
    expect(within(menu).getByRole('menuitem', { name: 'Share…' })).toBeInTheDocument()
    expect(within(menu).getByRole('menuitem', { name: 'Delete' })).toBeInTheDocument()
  })

  it('offers no sharing, delete or edit on an agent someone shared with you', async () => {
    mount({}, '/agents?open=a4')
    await screen.findByRole('heading', { name: 'Partner deal-desk' })
    expect(screen.queryByRole('button', { name: 'Actions for Partner deal-desk' })).toBeNull()
    expect(screen.queryByRole('link', { name: 'Edit' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Share' })).toBeNull()
  })

  it('lists only scheduled agents by their next run, and opens one in its conversation', async () => {
    const { container } = mount({}, '/agents?view=scheduled&open=a2', true)
    const list = await screen.findByRole('region', { name: 'Scheduled agents' })
    expect(
      within(list)
        .getAllByRole('link')
        .map((a) => a.dataset.agentRow),
    ).toEqual(['a2'])
    const row = container.querySelector<HTMLElement>('[data-agent-row="a2"]')!
    expect(row).toHaveTextContent(whenShort(ATTENTION_SCHEDULE.next_run_at))
    expect(within(row).getByTitle('Failed')).toHaveTextContent('Failed')
    expect(row).toHaveAttribute('href', '/agents?open=a2')
    expect(await screen.findByTitle('Conversation with Pipeline digest')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Display/ })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Filter' })).toBeNull()
  })

  it('sends the old Schedules page to the Scheduled view, and a schedule link to its agent', async () => {
    mount({}, '/agents/schedules#schedule-s1')
    expect(await screen.findByRole('heading', { name: 'Pipeline digest' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Scheduled' })).toHaveAttribute('aria-checked', 'true')
  })

  it('sends "what needs you" on the old Schedules page to the Needs you view', async () => {
    mount({}, '/agents/schedules?show=attention')
    await waitFor(() =>
      expect(screen.getByRole('radio', { name: /^Needs you/ })).toHaveAttribute(
        'aria-checked',
        'true',
      ),
    )
  })

  it('narrows the list with search', async () => {
    mount({}, '/agents?q=pipeline')
    await screen.findByRole('link', { name: /Pipeline digest/ })
    expect(screen.queryByRole('link', { name: /Close checker/ })).toBeNull()
  })

  it('sends a link into a builder section on to the builder', async () => {
    const replace = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign: vi.fn(), replace })
    mount({}, '/agents?open=a2&section=schedules&schedule=s1')
    await waitFor(() =>
      expect(replace).toHaveBeenCalledWith('/agents/build?open=a2&section=schedules&schedule=s1'),
    )
  })

  it('welcomes someone with no agents across the whole page, Agnes not counted', async () => {
    mount({
      'GET /api/v1/agents/index': () =>
        json({
          agents: [agent({ id: 'agnes', slug: 'default', name: 'Default', is_default: true })],
          attention_total: 0,
          chat_enabled: true,
          can_chat: true,
          is_admin: false,
        }),
      'GET /api/v1/agent-templates': () =>
        json({
          sections: [
            {
              key: 'team',
              templates: [
                {
                  id: 't1',
                  name: 'Revenue digest',
                  description: 'Weekly revenue summary',
                  owner_name: 'Dana',
                  access: 'everyone',
                  used_count: 0,
                },
              ],
            },
          ],
        }),
    })
    expect(await screen.findByLabelText('Describe a job')).toBeInTheDocument()
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1)
    expect(await screen.findByRole('link', { name: 'Start blank' })).toHaveAttribute(
      'href',
      '/agents/build?new=1',
    )
    expect(await screen.findByRole('link', { name: /Revenue digest/ })).toHaveAttribute(
      'href',
      '/agents/build?template=t1',
    )
    expect(screen.queryByRole('heading', { name: 'Agents' })).toBeNull()
    expect(screen.queryByText('Pick an agent to start a conversation.')).toBeNull()
  })

  it('hands a described job to the builder without putting it in the address', async () => {
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign, replace: vi.fn() })
    mount({
      'GET /api/v1/agents/index': () =>
        json({
          agents: [],
          attention_total: 0,
          chat_enabled: true,
          can_chat: true,
          is_admin: false,
        }),
    })
    const field = await screen.findByLabelText('Describe a job')
    expect(screen.getByRole('button', { name: 'Build it' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    await userEvent.type(field, '{Enter}')
    expect(assign).not.toHaveBeenCalled()
    await userEvent.type(field, 'Summarise the pipeline every Monday')
    await userEvent.click(screen.getByRole('button', { name: 'Build it' }))
    expect(assign).toHaveBeenCalledWith('/agents/build?new=1')
    expect(sessionStorage.getItem('agnes.agentBuilder.brief')).toBe(
      'Summarise the pipeline every Monday',
    )
    sessionStorage.removeItem('agnes.agentBuilder.brief')
  })
})

describe('AgentsPage list: order, status and empty states', () => {
  const AGNES = agent({
    id: 'agnes',
    slug: 'default',
    name: 'Default',
    role: null,
    is_default: true,
    deletable: false,
    updated_at: '2026-01-01T00:00:00Z',
    ownership: {
      kind: 'default',
      owner_name: null,
      owner_active: true,
      via_groups: [],
      via_everyone: false,
    },
  })
  const index = (agents: AgentIndexRow[], extra: Record<string, unknown> = {}) => ({
    'GET /api/v1/agents/index': () =>
      json({
        agents,
        attention_total: agents.reduce((n, a) => n + a.attention, 0),
        chat_enabled: true,
        can_chat: true,
        is_admin: false,
        ...extra,
      }),
  })
  const rowNames = (container: HTMLElement) =>
    [...container.querySelectorAll('[data-agent-row] .agents-row__name')].map((e) => e.textContent)
  const SHARED = AGENTS[3]!

  it('opens All as one list without Agnes and no group headings', async () => {
    const { container } = mount(index([...AGENTS, AGNES]))
    await screen.findByRole('link', { name: /Close checker/ })
    expect(rowNames(container)).not.toContain('Agnes')
    expect(container.querySelector('[data-agent-row="agnes"]')).toBeNull()
    expect(container.querySelector('.agents-split__group-title')).toBeNull()
    expect(screen.getByText('Scratch')).toBeInTheDocument()
  })

  it('leaves Agnes out under every grouping and ordering, and in Mine', async () => {
    const { container, unmount } = mount(index([...AGENTS, AGNES]), '/agents?group=stage')
    await screen.findByRole('link', { name: /Close checker/ })
    expect(rowNames(container)).not.toContain('Agnes')
    unmount()
    const owner = mount(index([...AGENTS, AGNES]), '/agents?group=owner&order=name')
    await screen.findByRole('link', { name: /Close checker/ })
    expect(rowNames(owner.container)).not.toContain('Agnes')
    owner.unmount()
    const mine = mount(index([...AGENTS, AGNES]), '/agents?view=mine')
    await screen.findByRole('link', { name: /Close checker/ })
    expect(rowNames(mine.container)).not.toContain('Agnes')
  })

  it('sends an old link to Agnes to the chat', async () => {
    const replace = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign: vi.fn(), replace })
    mount(index([...AGENTS, AGNES]), '/agents?open=agnes')
    await waitFor(() => expect(replace).toHaveBeenCalledWith('/chat'))
    replace.mockClear()
    mount(index([...AGENTS, AGNES]), '/agents?open=default')
    await waitFor(() => expect(replace).toHaveBeenCalledWith('/chat'))
  })

  it('names the status grouping and the default ordering for what they do', async () => {
    mount()
    await screen.findByRole('link', { name: /Close checker/ })
    await userEvent.click(screen.getByRole('button', { name: 'Display' }))
    expect(await screen.findByRole('combobox', { name: 'Grouping' })).toHaveTextContent('None')
    expect(screen.getByRole('combobox', { name: 'Ordering' })).toHaveTextContent('Name')
  })

  it('counts a failed run you started yourself as needing you', async () => {
    const failed = agent({ id: 'f1', name: 'Run-now failure', slug: 'f1', failed: true })
    const { container } = mount(index([failed]))
    await screen.findByRole('link', { name: /Run-now failure/ })
    expect(container.querySelector('[data-agent-row="f1"] .status-mark')).toHaveTextContent(
      'Failed',
    )
    expect(screen.getByRole('radio', { name: /^Needs you/ })).toHaveTextContent('1')
    await userEvent.click(screen.getByRole('radio', { name: /^Needs you/ }))
    expect(container.querySelector('[data-agent-row="f1"]')).not.toBeNull()
  })

  it('says what each empty pill is for, without blaming filters', async () => {
    const { unmount } = mount(index([SHARED]), '/agents?view=mine')
    expect(await screen.findByLabelText('Describe a job')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'New agent' })).toHaveLength(1)
    expect(screen.queryByText('Pick an agent to start a conversation.')).toBeNull()
    expect(screen.queryByText(/match these filters/)).toBeNull()
    unmount()
    const shared = mount(index([agent({})]), '/agents?view=shared')
    expect(await screen.findByText('Nobody has shared an agent with you yet.')).toBeInTheDocument()
    shared.unmount()
    mount(
      {
        ...index([SHARED]),
        'GET /api/v1/agent-schedules': () =>
          json({ data: [], attention_total: 0, lapsed_connections: [], runs_available: true }),
      },
      '/agents?view=scheduled',
    )
    expect(
      await screen.findByText(
        "Schedules on agents you own show up here. Agents shared with you run on their owner's schedules.",
      ),
    ).toBeInTheDocument()
  })

  it('offers Retry when the agents fail to load, without the pick-an-agent pane', async () => {
    let calls = 0
    mount({
      'GET /api/v1/agents/index': () => {
        calls += 1
        return calls === 1
          ? json({ detail: 'boom' }, 500)
          : json({ agents: AGENTS, attention_total: 1, chat_enabled: true, can_chat: true })
      },
    })
    expect(await screen.findByText('Could not load your agents.')).toBeInTheDocument()
    expect(screen.queryByText('Pick an agent to start a conversation.')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByRole('link', { name: /Close checker/ })).toBeInTheDocument()
  })

  it('says once that a bad link could not be opened, and opens nothing in its place', async () => {
    const toast = toastMock
    mount({}, '/agents?open=gone-agent')
    await screen.findByRole('link', { name: /Close checker/ })
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(
        "We couldn't open that agent. It may have been deleted or not shared with you.",
      ),
    )
    expect(toast).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('heading', { name: 'Pipeline digest' })).toBeNull()
    expect(screen.queryByText('Pick an agent to start a conversation.')).toBeNull()
    expect(
      screen.getByText(
        "We couldn't open that agent. It may have been deleted or not shared with you.",
      ),
    ).toBeInTheDocument()
  })

  it('opens an agent created a moment ago that the cached list does not have yet', async () => {
    const created = agent({ id: 'a-new', slug: 'weekly-reports', name: 'Weekly reports' })
    let calls = 0
    mount(
      {
        'GET /api/v1/agents/index': () => {
          calls += 1
          return json({
            agents: calls === 1 ? AGENTS : [...AGENTS, created],
            attention_total: 1,
            chat_enabled: true,
            can_chat: true,
            is_admin: false,
          })
        },
        'GET /api/v1/agents/a-new': () =>
          json({ id: 'a-new', greeting: null, instructions: 'Write the weekly report.' }),
        'GET /api/v1/agents/a-new/reach': () =>
          json({ agent_id: 'a-new', areas: [], acts_as_owner: [], acts_as_owner_hidden: 0 }),
        'GET /api/v1/agents/weekly-reports/runs': () => json({ data: [], has_more: false }),
      },
      '/agents?open=a-new',
    )
    expect(await screen.findByRole('heading', { name: 'Weekly reports' })).toBeInTheDocument()
    expect(calls).toBeGreaterThan(1)
    expect(toastMock).not.toHaveBeenCalledWith(
      "We couldn't open that agent. It may have been deleted or not shared with you.",
    )
  })

  it('opens an agent by its address, and accepts attention as the Needs you view', async () => {
    const { unmount } = mount({}, '/agents?open=partner')
    expect(await screen.findByRole('heading', { name: 'Partner deal-desk' })).toBeInTheDocument()
    unmount()
    mount({}, '/agents?view=attention')
    await waitFor(() =>
      expect(screen.getByRole('radio', { name: /^Needs you/ })).toHaveAttribute(
        'aria-checked',
        'true',
      ),
    )
  })

  it('puts a running agent first in Scheduled, then the soonest, and paused-only agents last under Paused', async () => {
    const at = (h: number) => new Date(Date.now() + h * 3_600_000).toISOString()
    const sched = (id: string, agentId: string, o: Record<string, unknown> = {}) => ({
      ...ATTENTION_SCHEDULE,
      id,
      agent_id: agentId,
      attention_count: 0,
      attention_run_ids: [],
      attention_summary: null,
      ...o,
    })
    const { container } = mount(
      {
        'GET /api/v1/agent-schedules': () =>
          json({
            data: [
              sched('s1', 'a1', { next_run_at: at(5) }),
              sched('s2', 'a2', { next_run_at: at(2) }),
              sched('s3', 'a3', { enabled: false, next_run_at: null }),
              sched('s4', 'a4', {
                next_run_at: at(9),
                last_run: { id: 'r1', status: 'running', started_at: new Date().toISOString() },
              }),
            ],
            attention_total: 0,
            lapsed_connections: [],
            runs_available: true,
          }),
      },
      '/agents?view=scheduled',
    )
    const active = await screen.findByRole('region', { name: 'Scheduled agents' })
    expect(
      within(active)
        .getAllByRole('link')
        .map((a) => a.dataset.agentRow),
    ).toEqual(['a4', 'a2', 'a1'])
    expect(container.querySelector('[data-agent-row="a4"]')).toHaveTextContent('Running now')
    const paused = screen.getByRole('region', { name: 'Paused' })
    expect(within(paused).getByRole('heading', { name: 'Paused' })).toBeInTheDocument()
    expect(
      within(paused)
        .getAllByRole('link')
        .map((a) => a.dataset.agentRow),
    ).toEqual(['a3'])
  })

  it('finds an agent by what it works with, its owner or its description, keeping the row to its name', async () => {
    const { container, unmount } = mount({}, '/agents?q=finance')
    await screen.findByRole('link', { name: /Close checker/ })
    expect(container.querySelector('[data-agent-row="a1"]')).toHaveTextContent(/^Close checker$/)
    unmount()
    const owner = mount({}, '/agents?q=okafor')
    await screen.findByRole('link', { name: /Partner deal-desk/ })
    expect(owner.container.querySelectorAll('[data-agent-row]')).toHaveLength(1)
    owner.unmount()
    const role = mount({}, '/agents?q=unreconciled')
    await screen.findByRole('link', { name: /Close checker/ })
    const closeRow = role.container.querySelector<HTMLElement>('[data-agent-row="a1"]')!
    expect(closeRow).toHaveAttribute('title', 'Flags unreconciled ledger lines')
    expect(closeRow.querySelector('[title]')).toBeNull()
    const name = closeRow.querySelector<HTMLElement>('.agents-row__name')!
    Object.defineProperty(name, 'scrollWidth', { configurable: true, value: 300 })
    Object.defineProperty(name, 'clientWidth', { configurable: true, value: 120 })
    fireEvent.pointerEnter(closeRow)
    expect(closeRow).toHaveAttribute('title', 'Close checker — Flags unreconciled ledger lines')
  })

  it('tells an admin where every agent lives, and hides the hint once dismissed', async () => {
    localStorage.removeItem('agnes.agents.adminHintDismissed:1')
    mount(index(AGENTS, { is_admin: true }))
    const hint = await screen.findByText(/You're an admin\. Every agent on this instance is in/)
    expect(within(hint.closest('.note') as HTMLElement).getByRole('link')).toHaveAttribute(
      'href',
      '/admin/agents',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Hide this hint' }))
    expect(screen.queryByText(/You're an admin/)).toBeNull()
    expect(localStorage.getItem('agnes.agents.adminHintDismissed:1')).toBe('1')
    localStorage.removeItem('agnes.agents.adminHintDismissed:1')
  })

  it('makes the views and the list one Tab stop each, with arrow keys inside', async () => {
    const { container } = mount()
    await screen.findByRole('link', { name: /Close checker/ })
    const views = screen.getAllByRole('radio')
    const group = screen.getByRole('radiogroup', { name: 'Show agents' })
    const stops = views.filter((t) => t.tabIndex === 0).length + (group.tabIndex === 0 ? 1 : 0)
    expect(stops).toBe(1)
    views[0]!.focus()
    await userEvent.keyboard('{ArrowRight}')
    expect(screen.getByRole('radio', { name: /^Needs you/ })).toHaveFocus()
    await userEvent.keyboard(' ')
    expect(screen.getByRole('radio', { name: /^Needs you/ })).toHaveAttribute(
      'aria-checked',
      'true',
    )
    await userEvent.click(screen.getByRole('radio', { name: 'All' }))
    const rows = [...container.querySelectorAll<HTMLElement>('[data-agent-row]')]
    expect(rows.filter((r) => r.tabIndex === 0).map((r) => r.dataset.agentRow)).toEqual(['a2'])
  })
})

describe('AgentsPage list: counts and publication state', () => {
  const withAgents = (agents: AgentIndexRow[], schedules: unknown[] = []) => ({
    'GET /api/v1/agents/index': () =>
      json({
        agents,
        attention_total: agents.reduce((n, a) => n + a.attention, 0),
        chat_enabled: true,
        can_chat: true,
        is_admin: false,
      }),
    'GET /api/v1/agent-schedules': () =>
      json({ data: schedules, attention_total: 0, lapsed_connections: [], runs_available: true }),
  })
  const row = (container: HTMLElement, id: string) =>
    container.querySelector(`[data-agent-row="${id}"]`) as HTMLElement

  it('says how many things need you on a row, and counts agents on the pill', async () => {
    const { container } = mount(
      withAgents([
        agent({ attention: 2, asking: 2 }),
        agent({
          id: 'a2',
          name: 'Pipeline digest',
          slug: 'pipeline-digest',
          attention: 1,
          asking: 1,
        }),
      ]),
    )
    await screen.findByRole('link', { name: /Close checker/ })
    expect(row(container, 'a1').querySelector('.status-mark')).toHaveTextContent('2 need you')
    expect(row(container, 'a2').querySelector('.status-mark')).toHaveTextContent(/^Needs you$/)
    expect(screen.getByRole('radio', { name: /^Needs you/ })).toHaveTextContent('2')
  })

  it('lists drafts last, marked Draft, with an outline face', async () => {
    const { container } = mount(withAgents([AGENTS[2]!, AGENTS[0]!]))
    await screen.findByRole('link', { name: /Scratch/ })
    expect(
      [...container.querySelectorAll<HTMLElement>('[data-agent-row]')].map(
        (r) => r.dataset.agentRow,
      ),
    ).toEqual(['a1', 'a3'])
    const draft = row(container, 'a3')
    expect(draft).toHaveTextContent(/^ScratchDraft$/)
    expect(draft).toHaveAttribute('data-quiet')
    expect(draft.querySelector('.aura--outline')).not.toBeNull()
    expect(row(container, 'a1')).not.toHaveAttribute('data-quiet')
    expect(row(container, 'a1').querySelector('.aura--outline')).toBeNull()
  })

  it('keeps run health in a draft’s status slot', async () => {
    const { container } = mount(withAgents([agent({ id: 'a3', status: 'draft', failed: true })]))
    await screen.findByRole('link', { name: /Close checker/ })
    expect(row(container, 'a3').querySelector('.status-mark')).toHaveTextContent('Failed')
  })

  it('shows an agent whose owner left as unavailable, without loading the conversation', async () => {
    mount(
      withAgents([
        agent({
          mine: false,
          ownership: {
            kind: 'shared',
            owner_name: 'Finn Okafor',
            owner_active: false,
            via_groups: [],
            via_everyone: false,
          },
        }),
      ]),
      '/agents?open=a1',
      true,
    )
    expect(await screen.findByText('Its owner left')).toBeInTheDocument()
    expect(screen.queryByTitle('Conversation with Close checker')).toBeNull()
  })

  it('keeps Unavailable in the status slot', async () => {
    const { container } = mount(
      withAgents([
        agent({
          mine: false,
          ownership: {
            kind: 'shared',
            owner_name: 'Finn Okafor',
            owner_active: false,
            via_groups: [],
            via_everyone: false,
          },
        }),
      ]),
    )
    await screen.findByRole('link', { name: /Close checker/ })
    expect(row(container, 'a1').querySelector('.status-mark')).toHaveTextContent('Unavailable')
  })

  it('hides drafts from All with Show: Drafts, keeps that in the link, and resets it', async () => {
    const { container, history } = mount(withAgents([AGENTS[0]!, AGENTS[2]!]))
    await screen.findByRole('link', { name: /Scratch/ })
    await userEvent.click(screen.getByRole('button', { name: 'Display' }))
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Drafts' }))
    await waitFor(() => expect(row(container, 'a3')).toBeNull())
    expect(history.location.search).toContain('drafts=hide')
    expect(row(container, 'a1')).not.toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Reset to default' }))
    expect(await screen.findByRole('link', { name: /Scratch/ })).toBeInTheDocument()
    expect(history.location.search).not.toContain('drafts')
  })

  it('still finds a hidden draft by search', async () => {
    const { container } = mount(withAgents([AGENTS[0]!, AGENTS[2]!]), '/agents?drafts=hide')
    await screen.findByRole('link', { name: /Close checker/ })
    expect(row(container, 'a3')).toBeNull()
    await userEvent.type(screen.getByRole('searchbox', { name: 'Search agents' }), 'scratch')
    expect(await screen.findByRole('link', { name: /Scratch/ })).toBeInTheDocument()
  })
})

describe('AgentsPage history', () => {
  it('moves between rows with the keyboard without adding history or opening another agent', async () => {
    const { history } = mount()
    await screen.findByRole('link', { name: /Close checker/ })
    await waitFor(() => expect(history.location.search).toContain('open=a2'))
    const start = history.length
    const row = document.querySelector<HTMLElement>('[data-agent-row="a2"]')!
    row.focus()
    await userEvent.keyboard('{ArrowDown}')
    expect(document.activeElement).not.toBe(row)
    expect(history.length).toBe(start)
    expect(history.location.search).toContain('open=a2')
  })

  it('picks a view with the keyboard without adding history', async () => {
    const { history } = mount()
    await screen.findByRole('link', { name: /Close checker/ })
    const start = history.length
    screen.getByRole('radio', { name: 'All' }).focus()
    await userEvent.keyboard('{ArrowRight} ')
    await waitFor(() => expect(history.location.search).toContain('view=needs_you'))
    expect(history.length).toBe(start)
    await userEvent.click(screen.getByRole('radio', { name: 'Scheduled' }))
    await waitFor(() => expect(history.location.search).toContain('view=scheduled'))
    expect(history.length).toBe(start + 1)
  })

  it('opens the run history as a step that Back closes first', async () => {
    const { history } = mount({}, '/agents?open=a2')
    await screen.findByRole('heading', { name: 'Pipeline digest' })
    await userEvent.click(screen.getByRole('button', { name: 'History' }))
    expect(await screen.findByRole('dialog', { name: /Run history/ })).toBeInTheDocument()
    history.back()
    await waitFor(() => expect(screen.queryByRole('dialog', { name: /Run history/ })).toBeNull())
    expect(screen.getByRole('heading', { name: 'Pipeline digest' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'History' }))
    expect(await screen.findByRole('dialog', { name: /Run history/ })).toBeInTheDocument()
    const before = history.length
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog', { name: /Run history/ })).toBeNull())
    expect(history.location.search).not.toContain('drawer')
    expect(history.length).toBeLessThanOrEqual(before)
  })
})

describe('AgentsPage status words, avatars and steps', () => {
  const withAgents = (agents: AgentIndexRow[], schedules: unknown[] = [ATTENTION_SCHEDULE]) => ({
    'GET /api/v1/agents/index': () =>
      json({
        agents,
        attention_total: agents.reduce((n, a) => n + a.attention, 0),
        chat_enabled: true,
        can_chat: true,
        is_admin: false,
      }),
    'GET /api/v1/agent-schedules': () =>
      json({ data: schedules, attention_total: 1, lapsed_connections: [], runs_available: true }),
  })
  const row = (container: HTMLElement, id: string) =>
    container.querySelector(`[data-agent-row="${id}"]`) as HTMLElement

  it('names a stuck run beside the count of what needs you in the header, and only the count in the row', async () => {
    const { container } = mount(
      withAgents([
        AGENTS[0]!,
        { ...AGENTS[1]!, attention: 3, asking: 2, failed: false, running: true, stuck: true },
        AGENTS[3]!,
      ]),
      '/agents?open=a2',
    )
    await screen.findByRole('heading', { name: 'Pipeline digest' })
    expect(row(container, 'a2').querySelector('.status-mark')).toHaveTextContent(/^2 need you$/)
    expect(document.querySelector('.actor-header__meta')).toHaveTextContent(
      /^2 need you · Running too long/,
    )
    expect(screen.getByRole('radio', { name: /^Needs you/ })).toHaveTextContent('1')
  })

  it('never puts a call-to-action badge on a shared agent the viewer cannot fix', async () => {
    const recipient = (o: Partial<AgentIndexRow>) => ({ ...AGENTS[3]!, ...o })
    const { container } = mount(
      withAgents(
        [
          AGENTS[0]!,
          recipient({ failed: true }),
          recipient({ id: 'a5', name: 'Churn watch', slug: 'churn', running: true, stuck: true }),
        ],
        [],
      ),
      '/agents?open=a4',
    )
    await screen.findByRole('heading', { name: 'Partner deal-desk' })
    expect(document.querySelector('.actor-header .aura')).toHaveClass('is-idle')
    expect(
      container.querySelector('.agents-split__list .aura:is(.is-error, .is-attention)'),
    ).toBeNull()
    expect(row(container, 'a4').querySelector('.status-mark')).toHaveTextContent('Failed')
  })

  it('draws drafts and unavailable agents without their colour beneath them', async () => {
    const { container } = mount(
      withAgents(
        [
          AGENTS[0]!,
          AGENTS[2]!,
          {
            ...AGENTS[3]!,
            ownership: { ...AGENTS[3]!.ownership, owner_active: false },
          },
        ],
        [],
      ),
      '/agents?open=a1',
    )
    await screen.findByRole('heading', { name: 'Close checker' })
    expect(row(container, 'a1').querySelector('.aura')).not.toHaveClass('aura--flat')
    expect(row(container, 'a3').querySelector('.aura')).toHaveClass('aura--flat')
    expect(row(container, 'a4').querySelector('.aura')).toHaveClass('aura--flat')
  })

  it('drops the needs-you tone from the agent while its handled mark can still be undone', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const { container } = mount({}, '/agents?view=scheduled&open=a2&schedule=s1')
    const scheduleRow = () => container.querySelector('[data-agent-row="a2"]')
    await waitFor(() => expect(scheduleRow()).toHaveTextContent('Failed'))
    await userEvent.click(
      await screen.findByRole('button', { name: 'Mark “Monday digest” as handled' }),
    )
    await waitFor(() => expect(scheduleRow()).not.toHaveTextContent('Failed'))
    expect(screen.getByRole('radio', { name: /^Needs you/ })).not.toHaveTextContent('1')
  })

  it('tells you when a deep link does not open', async () => {
    mount({}, '/agents?open=gone-agent')
    expect(
      await screen.findByText(
        "We couldn't open that agent. It may have been deleted or not shared with you.",
      ),
    ).toBeInTheDocument()
  })
})

describe('AgentsPage landing', () => {
  const LAST_OPEN = 'agnes.agents.last-open'
  const calm = AGENTS.map((a) => ({ ...a, attention: 0, failed: false }))
  const withAgents = (agents: AgentIndexRow[]) => ({
    'GET /api/v1/agents/index': () =>
      json({
        agents,
        attention_total: agents.reduce((n, a) => n + a.attention, 0),
        chat_enabled: true,
        can_chat: true,
        is_admin: false,
      }),
  })
  const opened = (history: { location: { search: string } }) =>
    new URLSearchParams(history.location.search).get('open')
  const SHARED_TOO = agent({
    id: 'a7',
    name: 'Audit trail',
    slug: 'audit',
    mine: false,
    editable: false,
    deletable: false,
    ownership: {
      kind: 'shared',
      owner_name: 'Lea Moreau',
      owner_active: true,
      via_groups: ['Finance'],
      via_everyone: false,
    },
  })

  beforeEach(() => localStorage.removeItem(LAST_OPEN))
  afterEach(() => localStorage.removeItem(LAST_OPEN))

  it('opens the first agent that needs you, in place, without a history step', async () => {
    const { history } = mount({}, PAGE, true)
    await waitFor(() => expect(opened(history)).toBe('a2'))
    expect(await screen.findByTitle('Conversation with Pipeline digest')).toBeInTheDocument()
    expect(screen.queryByText('Opened because it needs you')).toBeNull()
    expect(history.length).toBe(1)
  })

  it('normalises an unknown view to the one shown', async () => {
    const { history } = mount(withAgents(calm), '/agents?view=nope', true)
    await waitFor(() => expect(new URLSearchParams(history.location.search).get('view')).toBeNull())
  })

  it('opens the agent you last opened when nothing needs you', async () => {
    localStorage.setItem(LAST_OPEN, JSON.stringify({ '1': 'a4' }))
    const { history } = mount(withAgents(calm), PAGE, true)
    await waitFor(() => expect(opened(history)).toBe('a4'))
  })

  it('opens the first agent in the list when nothing needs you and none was opened before', async () => {
    const { history } = mount(withAgents(calm), PAGE, true)
    await waitFor(() => expect(opened(history)).toBe('a1'))
    expect(screen.queryByText('Opened because it needs you')).toBeNull()
  })

  it('remembers the agent you open for next time', async () => {
    const { history } = mount(withAgents(calm), PAGE, true)
    await waitFor(() => expect(opened(history)).toBe('a1'))
    await userEvent.click(screen.getByRole('link', { name: /Partner deal-desk/ }))
    await waitFor(() =>
      expect(JSON.parse(localStorage.getItem(LAST_OPEN) ?? '{}')).toEqual({ '1': 'a4' }),
    )
  })

  it('opens the first item in Needs you', async () => {
    const extra = agent({
      id: 'a5',
      name: 'Close prep',
      slug: 'close-prep',
      attention: 1,
      asking: 1,
    })
    localStorage.setItem(LAST_OPEN, JSON.stringify({ '1': 'a2' }))
    const { history } = mount(withAgents([...AGENTS, extra]), '/agents?view=needs_you', true)
    await waitFor(() => expect(opened(history)).toBe('a5'))
  })

  it('opens the next agent to run in Scheduled', async () => {
    const early = {
      ...ATTENTION_SCHEDULE,
      id: 's2',
      agent_id: 'a1',
      agent_slug: 'close-checker',
      agent_name: 'Close checker',
      name: 'Daily check',
      next_run_at: '2099-01-01T08:00:00Z',
      attention_count: 0,
      attention_run_ids: [],
      attention_summary: null,
    }
    const { history } = mount(
      {
        'GET /api/v1/agent-schedules': () =>
          json({
            data: [ATTENTION_SCHEDULE, early],
            attention_total: 1,
            lapsed_connections: [],
            runs_available: true,
          }),
      },
      '/agents?view=scheduled',
      true,
    )
    await waitFor(() => expect(opened(history)).toBe('a1'))
  })

  it('opens the shared agent you last used in Shared with me, else its first', async () => {
    localStorage.setItem(LAST_OPEN, JSON.stringify({ '1': 'a7' }))
    const used = mount(withAgents([...AGENTS, SHARED_TOO]), '/agents?view=shared', true)
    await waitFor(() => expect(opened(used.history)).toBe('a7'))
    used.unmount()
    localStorage.setItem(LAST_OPEN, JSON.stringify({ '1': 'a1' }))
    const fresh = mount(withAgents([...AGENTS, SHARED_TOO]), '/agents?view=shared', true)
    await waitFor(() => expect(opened(fresh.history)).toBe('a7'))
    fresh.unmount()
    localStorage.setItem(LAST_OPEN, JSON.stringify({ '1': 'a4' }))
    const other = mount(withAgents([...AGENTS, SHARED_TOO]), '/agents?view=shared', true)
    await waitFor(() => expect(opened(other.history)).toBe('a4'))
  })

  it('turns an old Mine view link into the Owner filter on All', async () => {
    const { history } = mount({}, '/agents?view=mine', true)
    await waitFor(() => expect(history.location.search).toContain('owner=Mine'))
    expect(history.location.search).not.toContain('view=')
  })

  it('chooses only from the agents the search leaves', async () => {
    const { history } = mount({}, '/agents?q=partner', true)
    await waitFor(() => expect(opened(history)).toBe('a4'))
  })

  it('passes over an agent whose owner left when another can open', async () => {
    const gone = agent({
      ...SHARED_TOO,
      id: 'a8',
      name: 'Old helper',
      slug: 'old-helper',
      ownership: { ...SHARED_TOO.ownership, owner_active: false },
    })
    localStorage.setItem(LAST_OPEN, JSON.stringify({ '1': 'a8' }))
    const { history } = mount(withAgents([...calm, gone]), PAGE, true)
    await waitFor(() => expect(opened(history)).toBe('a1'))
  })

  it('keeps the list first on a narrow screen', async () => {
    vi.stubGlobal(
      'matchMedia',
      (query: string) =>
        ({
          matches: query === '(max-width: 1023px)',
          media: query,
          addEventListener: () => undefined,
          removeEventListener: () => undefined,
        }) as unknown as MediaQueryList,
    )
    const { history } = mount({}, PAGE, true)
    await screen.findByRole('link', { name: /Close checker/ })
    await new Promise((r) => setTimeout(r, 30))
    expect(opened(history)).toBeNull()
  })

  it('opens nothing when the view has no agents', async () => {
    const { history } = mount(
      withAgents(AGENTS.filter((a) => a.mine)),
      '/agents?owner=Shared%20with%20me',
      true,
    )
    await screen.findByText('Nobody has shared an agent with you yet.')
    await new Promise((r) => setTimeout(r, 30))
    expect(opened(history)).toBeNull()
  })

  it('opens nothing after a link that could not be opened', async () => {
    const { history } = mount({}, '/agents?open=gone-agent', true)
    await waitFor(() =>
      expect(toastMock).toHaveBeenCalledWith(
        "We couldn't open that agent. It may have been deleted or not shared with you.",
      ),
    )
    await new Promise((r) => setTimeout(r, 30))
    expect(opened(history)).toBeNull()
  })

  it('opens no agent in the Templates view', async () => {
    const { history } = mount({}, '/agents?view=templates', true)
    await screen.findByRole('radio', { name: 'Templates', checked: true })
    await new Promise((r) => setTimeout(r, 30))
    expect(opened(history)).toBeNull()
  })
})

describe('AgentsPage conversation messages', () => {
  const fromFrame = (frame: HTMLIFrameElement, data: Record<string, unknown>) =>
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data,
          origin: window.location.origin,
          source: frame.contentWindow,
        }),
      )
    })

  it('saves the agent as a template when its conversation menu asks, then opens it in Templates', async () => {
    const bodies: unknown[] = []
    const { history } = mount(
      {
        'GET /api/v1/agent-templates': () =>
          json({
            sections: bodies.length
              ? [
                  {
                    key: 'mine',
                    title: 'Yours',
                    templates: [
                      {
                        id: 'e9',
                        name: 'Close checker',
                        description: null,
                        owner_name: 'Dana',
                        access: 'private',
                        used_count: 0,
                      },
                    ],
                  },
                ]
              : [],
          }),
        'POST /api/v1/agents/a1/template': async (req) => {
          bodies.push(await req.json())
          return json(
            {
              id: 'e9',
              name: 'Close checker',
              description: null,
              owner_name: 'Dana',
              access: 'private',
              used_count: 0,
            },
            201,
          )
        },
      },
      '/agents?open=a1',
      true,
    )
    const frame = (await screen.findByTitle('Conversation with Close checker')) as HTMLIFrameElement
    fromFrame(frame, { type: 'agnes:agent-save-template', agentId: 'a1' })
    await userEvent.click(await screen.findByRole('button', { name: 'Save template' }))
    await waitFor(() =>
      expect(bodies).toEqual([
        expect.objectContaining({ name: 'Close checker', access: 'private' }),
      ]),
    )
    await waitFor(() => expect(history.location.search).toContain('tpl=e9'))
    expect(history.location.search).toContain('view=templates')
  })

  it('shows the agent list from a link before the conversation paints, holding back the rest', async () => {
    let scheduleCalls = 0
    window.history.replaceState(null, '', '/agents?open=a1')
    onTestFinished(() => window.history.replaceState(null, '', '/'))
    mount(
      {
        'GET /api/v1/agent-schedules': () => {
          scheduleCalls += 1
          return json({
            data: [],
            attention_total: 0,
            lapsed_connections: [],
            runs_available: true,
          })
        },
      },
      '/agents?open=a1',
      true,
    )
    expect(await screen.findByRole('link', { name: /Partner deal-desk/ })).toBeInTheDocument()
    expect(scheduleCalls).toBe(0)
    const frame = (await screen.findByTitle('Conversation with Close checker')) as HTMLIFrameElement
    fromFrame(frame, { type: 'agnes:history-painted', chatId: null })
    await waitFor(() => expect(scheduleCalls).toBe(1))
  })

  it('keeps a conversation opened by slug in place until it paints', async () => {
    let scheduleCalls = 0
    window.history.replaceState(null, '', '/agents?open=partner')
    onTestFinished(() => window.history.replaceState(null, '', '/'))
    const { history } = mount(
      {
        'GET /api/v1/agent-schedules': () => {
          scheduleCalls += 1
          return json({
            data: [],
            attention_total: 0,
            lapsed_connections: [],
            runs_available: true,
          })
        },
      },
      '/agents?open=partner',
      true,
    )
    const frame = (await screen.findByTitle(
      'Conversation with Partner deal-desk',
    )) as HTMLIFrameElement
    await screen.findByRole('link', { name: /Pipeline digest/ })
    expect(scheduleCalls).toBe(0)
    expect(history.location.search).toContain('open=partner')
    expect(screen.getByTitle('Conversation with Partner deal-desk')).toBe(frame)
    fromFrame(frame, { type: 'agnes:history-painted', chatId: null })
    await waitFor(() => expect(history.location.search).toContain('open=a4'))
    await waitFor(() => expect(scheduleCalls).toBe(1))
  })

  it('keeps the conversation the frame reports before the agents load', async () => {
    const { history } = mount({}, '/agents?open=a1&session=s-9', true)
    const frame = (await screen.findByTitle('Conversation')) as HTMLIFrameElement
    fromFrame(frame, {
      type: 'agnes:agent-conversation-session',
      agentId: 'a1',
      sessionId: 's-9',
      pinned: false,
    })
    fromFrame(frame, { type: 'agnes:history-painted', chatId: 's-9' })
    await screen.findByTitle('Conversation with Close checker')
    await waitFor(() => expect(history.location.search).not.toContain('session='))
  })

  it('ignores a save-template request for another agent', async () => {
    mount({}, '/agents?open=a1', true)
    const frame = (await screen.findByTitle('Conversation with Close checker')) as HTMLIFrameElement
    fromFrame(frame, { type: 'agnes:agent-save-template', agentId: 'a2' })
    await new Promise((r) => setTimeout(r, 30))
    expect(screen.queryByRole('button', { name: 'Save template' })).toBeNull()
  })

  it('duplicates the agent when its conversation menu asks, then opens the copy', async () => {
    const calls: string[] = []
    const { history } = mount(
      {
        'POST /api/v1/agents/a1/duplicate': () => {
          calls.push('duplicate')
          return json(
            {
              id: 'a2',
              slug: 'pipeline-digest',
              name: 'Close checker (copy)',
              status: 'ready',
              dropped_items: 1,
              dropped: [{ type: 'data_package', count: 1 }],
            },
            201,
          )
        },
      },
      '/agents?open=a1',
      true,
    )
    const frame = (await screen.findByTitle('Conversation with Close checker')) as HTMLIFrameElement
    fromFrame(frame, { type: 'agnes:agent-duplicate', agentId: 'a1' })
    await waitFor(() => expect(calls).toEqual(['duplicate']))
    await waitFor(() => expect(history.location.search).toContain('open=a2'))
    expect(toastMock).toHaveBeenCalledWith(
      'Made your own copy, “Close checker (copy)”. Left out: one data package you can’t access. Attach your own data in Edit agent.',
      'success',
      { action: expect.objectContaining({ label: 'Edit agent' }) },
    )
  })

  it('clears the Shared with me filter so the copy shows in the list', async () => {
    const { history } = mount(
      {
        'POST /api/v1/agents/a1/duplicate': () =>
          json(
            {
              id: 'a2',
              slug: 'close-checker-copy',
              name: 'Close checker (copy)',
              status: 'ready',
              dropped_items: 0,
              dropped: [],
            },
            201,
          ),
      },
      '/agents?owner=Shared%20with%20me&open=a1',
      true,
    )
    const frame = (await screen.findByTitle('Conversation with Close checker')) as HTMLIFrameElement
    fromFrame(frame, { type: 'agnes:agent-duplicate', agentId: 'a1' })
    await waitFor(() => expect(history.location.search).toContain('open=a2'))
    expect(history.location.search).not.toContain('owner=')
    expect(toastMock).toHaveBeenCalledWith(
      'Made your own copy, “Close checker (copy)”.',
      'success',
      {},
    )
  })

  it('asks before deleting when the conversation menu asks, and shares from the header', async () => {
    mount({}, '/agents?open=a1', true)
    const frame = (await screen.findByTitle('Conversation with Close checker')) as HTMLIFrameElement
    fromFrame(frame, { type: 'agnes:agent-delete', agentId: 'a1' })
    const del = await screen.findByRole('dialog', { name: 'Delete “Close checker”?' })
    await userEvent.click(within(del).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    fromFrame(frame, { type: 'agnes:agent-share', agentId: 'a1' })
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
  })

  it('shows the files of the conversation the frame reports in the panel', async () => {
    mount(
      {
        'GET /api/chat/sessions/s-77/files': () =>
          json({
            files: [
              {
                path: 'outputs/close.xlsx',
                name: 'close.xlsx',
                size_bytes: 10,
                modified_at: '2026-10-12T08:00:00Z',
              },
            ],
            truncated: false,
          }),
        'GET /api/chat/agents/a1/runs': () => json({ items: [], live: true }),
      },
      '/agents?open=a1',
      true,
    )
    const frame = (await screen.findByTitle('Conversation with Close checker')) as HTMLIFrameElement
    fromFrame(frame, { type: 'agnes:agent-conversation-session', agentId: 'a1', sessionId: 's-77' })
    fromFrame(frame, { type: 'agnes:agent-panel', open: true })
    await userEvent.click(await screen.findByRole('radio', { name: /^Files/ }))
    expect(await screen.findByRole('link', { name: /close\.xlsx/ })).toHaveAttribute(
      'href',
      '/api/chat/sessions/s-77/files/download?path=outputs%2Fclose.xlsx',
    )
  })

  it('says calmly that conversation files are not available when the instance has no chat backend', async () => {
    mount(
      {
        'GET /api/chat/sessions/s-77/files': () =>
          json({ detail: 'kai_integration_not_configured' }, 503),
        'GET /api/chat/agents/a1/runs': () => json({ items: [], live: true }),
      },
      '/agents?open=a1',
      true,
    )
    const frame = (await screen.findByTitle('Conversation with Close checker')) as HTMLIFrameElement
    fromFrame(frame, { type: 'agnes:agent-conversation-session', agentId: 'a1', sessionId: 's-77' })
    fromFrame(frame, { type: 'agnes:agent-panel', open: true })
    await userEvent.click(await screen.findByRole('radio', { name: /^Files/ }))
    expect(
      await screen.findByText('Conversation files are not available on this instance right now.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  })
})
