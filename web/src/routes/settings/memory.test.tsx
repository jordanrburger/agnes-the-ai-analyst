import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PAGE = '/settings/memory'
const AGENTS = '/api/v1/agents'
const AGENT = '/api/v1/agents/a1'
const MEMORIES = '/api/v1/agents/a1/memories'

type Handler = (req: Request) => Response | Promise<Response>
type Row = {
  id: string
  agent_id: string
  content: string
  status: string
  flags: unknown[]
  created_at?: string
  activated_at?: string | null
  source_session_id?: string | null
  reason?: string | null
  replaces_id?: string | null
  in_budget?: boolean | null
}

const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function note(id: string, status: string, content: string, extra: Partial<Row> = {}): Row {
  return {
    id,
    agent_id: 'a1',
    content,
    status,
    flags: [],
    created_at: '2026-10-01T09:00:00Z',
    activated_at: status === 'active' ? '2026-10-02T09:00:00Z' : null,
    source_session_id: null,
    reason: null,
    replaces_id: null,
    in_budget: status === 'active' ? true : null,
    ...extra,
  }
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

function mount({
  rows = [] as Row[],
  mode = 'propose',
  agents,
  overrides = {},
}: {
  rows?: Row[]
  mode?: string
  agents?: unknown
  overrides?: Record<string, Handler>
} = {}) {
  const state = { rows: [...rows], mode }
  handlers.set(`GET ${AGENTS}`, () =>
    json(
      agents ?? {
        data: [
          { id: 'other', is_default: true, owner_user_id: '2', memory_write_mode: 'off' },
          { id: 'a1', is_default: true, owner_user_id: '1', memory_write_mode: state.mode },
        ],
      },
    ),
  )
  handlers.set(`GET ${MEMORIES}`, () =>
    json({ data: state.rows, has_more: false, next_cursor: null }),
  )
  handlers.set(`PUT ${AGENT}`, async (req) => {
    const body = (await req.json()) as { memory_write_mode: string }
    state.mode = body.memory_write_mode
    return json({ id: 'a1', is_default: true, owner_user_id: '1', memory_write_mode: state.mode })
  })
  handlers.set(`POST ${MEMORIES}`, async (req) => {
    const body = (await req.json()) as { content: string }
    const row = note('m-new', 'active', body.content)
    state.rows.push(row)
    return json(row, 201)
  })
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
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
  return state
}

async function group(name: string) {
  const heading = await screen.findByRole('heading', { name })
  const card = heading.closest<HTMLElement>('.pattern-section')
  if (!card) throw new Error(`no card for ${name}`)
  const toggle = within(heading).queryByRole('button')
  if (toggle?.getAttribute('aria-expanded') === 'false') await userEvent.click(toggle)
  return within(card)
}

const THREE = [
  note('m-pending', 'pending', 'Prefers weekly summaries', { reason: 'Asked twice for a recap' }),
  note('m-active', 'active', 'Works in the finance team', { source_session_id: 's-9' }),
  note('m-archived', 'archived', 'Uses Excel for pivots'),
]

describe('UserMemoriesPage', () => {
  it('renders the three groups from one list with their actions', async () => {
    mount({ rows: THREE })
    expect(await screen.findByRole('heading', { name: 'My memory' })).toBeInTheDocument()

    const waiting = await group('Waiting for you')
    expect(await waiting.findByText('Prefers weekly summaries')).toBeInTheDocument()
    expect(waiting.getByText('Asked twice for a recap')).toBeInTheDocument()
    expect(waiting.getByRole('button', { name: 'Save' })).toBeInTheDocument()
    expect(waiting.getByRole('button', { name: 'Dismiss' })).toBeInTheDocument()

    const active = await group('My notes')
    expect(active.getByText('Works in the finance team')).toBeInTheDocument()
    expect(active.getByRole('link', { name: 'From a conversation' })).toHaveAttribute(
      'href',
      '/chat?session=s-9',
    )
    expect(active.getByRole('button', { name: 'Edit' })).toBeInTheDocument()
    expect(active.getByRole('button', { name: 'Remove' })).toBeInTheDocument()

    const removed = await group('Removed')
    expect(removed.getByText('Uses Excel for pivots')).toBeInTheDocument()
    expect(removed.getByRole('button', { name: 'Restore' })).toBeInTheDocument()
    expect(removed.getByRole('button', { name: 'Delete for good' })).toBeInTheDocument()
  })

  it('sends the row actions, and deletes only after the confirm', async () => {
    const user = userEvent.setup()
    const patched = (id: string) => async (req: Request) => {
      const body = (await req.json()) as { action: string }
      return json(note(id, body.action === 'archive' ? 'archived' : 'active', 'x'))
    }
    mount({
      rows: THREE,
      overrides: {
        [`PATCH ${MEMORIES}/m-pending`]: patched('m-pending'),
        [`PATCH ${MEMORIES}/m-active`]: patched('m-active'),
        [`PATCH ${MEMORIES}/m-archived`]: patched('m-archived'),
        [`DELETE ${MEMORIES}/m-archived`]: () => new Response(null, { status: 204 }),
      },
    })
    const body = (path: string) =>
      calls.filter((c) => c.method === 'PATCH' && c.path === path).map((c) => c.body)

    await user.click((await group('Waiting for you')).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(body(`${MEMORIES}/m-pending`)).toEqual([{ action: 'approve' }]))

    await user.click((await group('My notes')).getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(body(`${MEMORIES}/m-active`)).toEqual([{ action: 'archive' }]))

    await user.click((await group('Removed')).getByRole('button', { name: 'Restore' }))
    await waitFor(() => expect(body(`${MEMORIES}/m-archived`)).toEqual([{ action: 'restore' }]))

    await user.click((await group('Removed')).getByRole('button', { name: 'Delete for good' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    const dialog = await screen.findByRole('dialog', { name: 'Delete this note for good?' })
    await user.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual([
        `${MEMORIES}/m-archived`,
      ]),
    )
  })

  it('edits an active note in a dialog prefilled with its text', async () => {
    const user = userEvent.setup()
    mount({
      rows: THREE,
      overrides: {
        [`PATCH ${MEMORIES}/m-active`]: () =>
          json(note('m-active', 'active', 'Works in the data team')),
      },
    })
    await user.click(await (await group('My notes')).findByRole('button', { name: 'Edit' }))
    const dialog = await screen.findByRole('dialog', { name: 'Edit note' })
    const text = within(dialog).getByRole('textbox', { name: 'Note text' })
    expect(text).toHaveValue('Works in the finance team')
    await user.clear(text)
    await user.type(text, 'Works in the data team')
    await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))
    await waitFor(() =>
      expect(
        calls.find((c) => c.method === 'PATCH' && c.path === `${MEMORIES}/m-active`)?.body,
      ).toEqual({ action: 'edit', content: 'Works in the data team' }),
    )
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Edit note' })).toBeNull())
  })

  it('adds a note and shows it under Active', async () => {
    const user = userEvent.setup()
    mount({ rows: [] })
    const add = await screen.findByRole('button', { name: 'Add' })
    await user.click(add)
    expect(screen.getByRole('textbox', { name: 'Add a note' })).toHaveFocus()
    expect(calls.some((c) => c.method === 'POST' && c.path === MEMORIES)).toBe(false)
    await user.type(screen.getByRole('textbox', { name: 'Add a note' }), 'Reports in CZK')
    await user.click(add)
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'POST' && c.path === MEMORIES)?.body).toEqual({
        content: 'Reports in CZK',
      }),
    )
    expect(await (await group('My notes')).findByText('Reports in CZK')).toBeInTheDocument()
  })

  it('keeps a note typed while the previous one was being added', async () => {
    const user = userEvent.setup()
    let release: () => void = () => undefined
    mount({
      overrides: {
        [`POST ${MEMORIES}`]: async (req) => {
          const body = (await req.json()) as { content: string }
          await new Promise<void>((resolve) => {
            release = resolve
          })
          return json(note('m-new', 'active', body.content), 201)
        },
      },
    })
    const box = await screen.findByRole('textbox', { name: 'Add a note' })
    await user.type(box, 'Use CZK')
    await user.click(screen.getByRole('button', { name: 'Add' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    await user.clear(box)
    await user.type(box, 'Prefer weekly reports')
    release()
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'GET' && c.path === MEMORIES).length).toBeGreaterThan(
        1,
      ),
    )
    expect(box).toHaveValue('Prefer weekly reports')
  })

  it.each([
    ['propose', /Ask before saving/],
    ['auto', /Save automatically/],
    ['off', /Don't remember/],
  ] as const)('shows the %s setting as the selected choice', async (mode, name) => {
    mount({ mode })
    const choice = await screen.findByRole('radio', { name })
    await waitFor(() => expect(choice).toBeChecked())
    expect(screen.getAllByRole('radio', { checked: true })).toHaveLength(1)
  })

  it('counts only active notes in the footer', async () => {
    mount({
      rows: [
        note('m1', 'active', 'abcdef'),
        note('m2', 'active', 'ghijkl'),
        note('m3', 'pending', 'not counted'),
        note('m4', 'archived', 'not counted either'),
      ],
    })
    expect(
      await screen.findByText(
        '2 notes · 12 of 24 000 characters used. When the limit is reached, notes that no longer fit stop being loaded.',
      ),
    ).toBeInTheDocument()
  })

  it('saves each choice the person picks', async () => {
    const user = userEvent.setup()
    mount({ mode: 'propose' })
    await screen.findByRole('radio', { name: /Ask before saving/ })
    await user.click(screen.getByRole('radio', { name: /Save automatically/ }))
    await user.click(screen.getByRole('radio', { name: /Don't remember/ }))
    await user.click(screen.getByRole('radio', { name: /Save automatically/ }))
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'PUT').map((c) => c.body)).toEqual([
        { memory_write_mode: 'auto' },
        { memory_write_mode: 'off' },
        { memory_write_mode: 'auto' },
      ]),
    )
  })

  it('says the Active group is empty, not that nothing is remembered, when other notes exist', async () => {
    mount({ rows: [note('m-archived', 'archived', 'Uses Excel for pivots')] })
    const active = await group('My notes')
    expect(await active.findByText('No active notes.')).toBeInTheDocument()
    expect(screen.queryByText(/Nothing remembered yet/)).toBeNull()
  })

  it('says nothing is remembered yet when there are no notes at all', async () => {
    mount()
    const active = await group('My notes')
    expect(await active.findByText(/Nothing remembered yet/)).toBeInTheDocument()
  })

  it('shows the empty state when there is no default agent, and creates nothing', async () => {
    mount({
      agents: {
        data: [{ id: 'shared', is_default: true, owner_user_id: '2', memory_write_mode: 'auto' }],
      },
    })
    expect(
      await screen.findByText(/Agnes starts remembering from your next conversation/),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Start a conversation' })).toHaveAttribute(
      'href',
      '/chat',
    )
    expect(screen.queryByRole('switch', { name: 'Remember things about me' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Add' })).toBeNull()
    expect(calls.filter((c) => c.method === 'POST' || c.method === 'PUT')).toEqual([])
    expect(calls.some((c) => c.path === '/api/v1/agents/shared/memories')).toBe(false)
  })
})
