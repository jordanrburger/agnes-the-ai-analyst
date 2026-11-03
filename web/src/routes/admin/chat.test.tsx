import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import { toastShown } from '../../test-toasts'

const PAGE = '/admin/chat'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; accept: string | null }[] = []

class FakeSocket {
  static instances: FakeSocket[] = []
  onopen: (() => void) | null = null
  onmessage: ((ev: { data: string }) => void) | null = null
  onclose: ((ev: { code: number }) => void) | null = null
  closed = false
  constructor(public url: string) {
    FakeSocket.instances.push(this)
  }
  close() {
    this.closed = true
  }
  emit(payload: unknown) {
    this.onmessage?.({ data: JSON.stringify(payload) })
  }
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  FakeSocket.instances = []
  vi.stubGlobal('WebSocket', FakeSocket)
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    calls.push({ method: req.method, path: url.pathname, accept: req.headers.get('accept') })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const SESSION = {
  id: 'chat-1',
  user_email: 'alice@example.com',
  state: 'running',
  pid: 4242,
  started_at: '2026-09-30T10:00:00+00:00',
  last_activity: '2026-09-30T10:05:00+00:00',
  crash_count: 2,
}
const SECOND = { ...SESSION, id: 'chat-2', user_email: 'bob@example.com', pid: null }

function rowOf(text: string) {
  return screen.getByText(text).closest('tr') as HTMLElement
}

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /admin/chat', () => json({ sessions: [SESSION, SECOND] }))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PAGE] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('AdminChatPage', () => {
  it('renders the legacy header and one row per live session', async () => {
    mount()
    await screen.findByText('chat-1')
    expect(screen.getByRole('heading', { name: 'Chat runners' })).toBeInTheDocument()
    expect(screen.getByText(/tail a run\.log or kill a stuck session/)).toBeInTheDocument()
    for (const header of ['ID', 'User', 'State', 'Started', 'Last activity', 'Crashes']) {
      expect(screen.getByRole('columnheader', { name: header })).toBeInTheDocument()
    }
    const row = rowOf('chat-1')
    expect(within(row).getByText('alice@example.com')).toBeInTheDocument()
    expect(within(row).getByText('running')).toBeInTheDocument()
    expect(within(row).getByText('2026-09-30T10:00:00+00:00')).toBeInTheDocument()
    expect(within(row).getByText('2')).toBeInTheDocument()
    expect(within(row).getByRole('button', { name: 'Tail' })).toBeInTheDocument()
    expect(rowOf('chat-2')).toBeInTheDocument()
    expect(row.closest('table')).toHaveClass('data-table--pinned-actions')
  })

  it('asks the content-negotiated route for JSON', async () => {
    mount()
    await screen.findByText('chat-1')
    const list = calls.find((c) => c.method === 'GET' && c.path === '/admin/chat')
    expect(list?.accept).toContain('application/json')
  })

  it('shows the legacy empty state when no session is live', async () => {
    mount({ 'GET /admin/chat': () => json({ sessions: [] }) })
    await screen.findByText('No active chat sessions.')
  })

  it('shows the empty state when chat is disabled on the instance', async () => {
    mount({ 'GET /admin/chat': () => json({ sessions: [], warning: 'chat_disabled' }) })
    await screen.findByText('No active chat sessions.')
  })

  it('reports a failed list request', async () => {
    mount({ 'GET /admin/chat': () => json({ detail: 'boom' }, 500) })
    await screen.findByText('Failed to load: boom')
    await toastShown(
      'Failed to load chat sessions: Something went wrong on the server. Reload the page and try again.',
      'error',
    )
  })

  it('kills a session after the legacy confirmation', async () => {
    mount({ 'DELETE /admin/chat/chat-1': () => new Response(null, { status: 204 }) })
    await screen.findByText('chat-1')
    await userEvent.click(within(rowOf('chat-1')).getByRole('button', { name: 'Kill' }))
    const dialog = screen.getByRole('dialog', { name: 'Kill session?' })
    expect(within(dialog).getByText('Session chat-1 will be terminated.')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Kill session' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.path === '/admin/chat/chat-1')).toBe(
        true,
      ),
    )
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'GET' && c.path === '/admin/chat')).toHaveLength(2),
    )
  })

  it('does not kill when the confirmation is cancelled', async () => {
    mount()
    await screen.findByText('chat-1')
    await userEvent.click(within(rowOf('chat-1')).getByRole('button', { name: 'Kill' }))
    const dialog = screen.getByRole('dialog', { name: 'Kill session?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  })

  it('reports a failed kill with the server detail', async () => {
    mount({ 'DELETE /admin/chat/chat-1': () => json({ detail: 'chat_disabled' }, 503) })
    await screen.findByText('chat-1')
    await userEvent.click(within(rowOf('chat-1')).getByRole('button', { name: 'Kill' }))
    const dialog = screen.getByRole('dialog', { name: 'Kill session?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Kill session' }))
    await screen.findByText(
      'Kill failed: Something went wrong on the server. Reload the page and try again.',
    )
  })

  it('tails a session into the side panel over the ticketed WebSocket', async () => {
    mount({
      'POST /admin/chat/chat-1/tail-ticket': () =>
        json({ ticket: 't1', ws_url: '/admin/chat/chat-1/tail?ticket=t1' }),
    })
    await screen.findByText('chat-1')
    await userEvent.click(within(rowOf('chat-1')).getByRole('button', { name: 'Tail' }))
    await waitFor(() => expect(FakeSocket.instances).toHaveLength(1))
    const socket = FakeSocket.instances[0]!
    expect(socket.url).toBe('ws://localhost:3000/admin/chat/chat-1/tail?ticket=t1')
    act(() => {
      socket.onopen?.()
      socket.emit({ type: 'line', text: 'first line' })
      socket.emit({ type: 'line', text: 'second line' })
    })
    const panel = screen.getByRole('dialog', { name: 'Session tail' })
    expect(within(panel).getByText(/first line\s+second line/)).toBeInTheDocument()
    expect(within(panel).getByRole('status')).toHaveTextContent('Following run.log')
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(socket.closed).toBe(true))
  })

  it('says so when the session has no run.log', async () => {
    mount({
      'POST /admin/chat/chat-1/tail-ticket': () =>
        json({ ticket: 't1', ws_url: '/admin/chat/chat-1/tail?ticket=t1' }),
    })
    await screen.findByText('chat-1')
    await userEvent.click(within(rowOf('chat-1')).getByRole('button', { name: 'Tail' }))
    await waitFor(() => expect(FakeSocket.instances).toHaveLength(1))
    const socket = FakeSocket.instances[0]!
    act(() => {
      socket.emit({ type: 'no_log' })
      socket.onclose?.({ code: 1000 })
    })
    expect(screen.getByRole('status')).toHaveTextContent('This session has no run.log yet.')
  })

  it('reports a tail whose connection was rejected as failed, not closed', async () => {
    mount({
      'POST /admin/chat/chat-1/tail-ticket': () =>
        json({ ticket: 't1', ws_url: '/admin/chat/chat-1/tail?ticket=t1' }),
    })
    await screen.findByText('chat-1')
    await userEvent.click(within(rowOf('chat-1')).getByRole('button', { name: 'Tail' }))
    await waitFor(() => expect(FakeSocket.instances).toHaveLength(1))
    act(() => FakeSocket.instances[0]!.onclose?.({ code: 4503 }))
    expect(screen.getByRole('status')).toHaveTextContent('Tail failed.')
  })

  it('reports a failed tail ticket', async () => {
    mount({
      'POST /admin/chat/chat-1/tail-ticket': () => json({ detail: 'session_not_found' }, 404),
    })
    await screen.findByText('chat-1')
    await userEvent.click(within(rowOf('chat-1')).getByRole('button', { name: 'Tail' }))
    await screen.findByText('Tail failed: session_not_found')
    expect(FakeSocket.instances).toHaveLength(0)
  })
})
