import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { CHANGED, OPEN } from './events'
import { ShareRequestReviewIsland } from './ShareRequestReviewIsland'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const request = (id: string, group: string) => ({
  request_id: id,
  group_id: `g-${id}`,
  group,
  requested_by_email: 'dana@example.com',
  requested_by_owner: true,
  is_everyone: false,
  member_count: 3,
  created_at: '2026-10-08T10:00:00Z',
})

const agentRow = (pending: unknown[]) => ({
  id: 'a1',
  name: 'Monthly close checker',
  slug: 'a1',
  role: 'Checks the books',
  status: 'ready',
  is_default: false,
  owner_id: 'u-a1',
  owner_email: 'dana@example.com',
  owner_name: 'Dana Novak',
  owner_state: 'active',
  reach: {
    kind: 'narrowed',
    knowledge: 0,
    plugins: 0,
    knowledge_names: [],
    plugin_names: [],
    packages: 0,
    collections: 0,
    memory_domains: 0,
    skills: 0,
    connections: 0,
    tables_mode: 'selected',
    plugins_mode: 'selected',
    connections_mode: 'selected',
    memory_mode: 'selected',
  },
  pending_shares: pending,
  shares: [],
  shares_known: true,
  live_tokens: 0,
  tokens_known: true,
  updated_at: null,
})

let pending: ReturnType<typeof request>[]
let decided: string[]
let inventoryReads: number
let queueUnreadable: boolean
let history: { id: string; status: string; decided_by_email: string | null }[]
const toasts: string[] = []
const changes: number[] = []
const onChanged = () => changes.push(1)

beforeEach(() => {
  pending = [request('r1', 'Finance')]
  decided = []
  inventoryReads = 0
  queueUnreadable = false
  history = []
  toasts.length = 0
  changes.length = 0
  document.addEventListener(CHANGED, onChanged)
  vi.stubGlobal('appToast', (opts: { msg: string }) => toasts.push(opts.msg))
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const { pathname } = new URL(req.url)
    if (req.method === 'GET' && pathname === '/api/admin/agents') {
      inventoryReads += 1
      return json({
        approvals_enabled: true,
        pending_total: queueUnreadable ? null : pending.length,
        rows: [agentRow(queueUnreadable ? [] : pending)],
        total: 1,
        leaver_count: 0,
        leaver_tokens: 0,
        owners: 1,
      })
    }
    if (req.method === 'GET' && pathname.endsWith('/sharing-history')) return json({ events: [] })
    if (req.method === 'GET' && pathname === '/api/admin/share-requests')
      return json({ data: history, total: history.length, limit: 500, skip: 0 })
    if (req.method === 'GET' && pathname.endsWith('/share-preview'))
      return json({
        agent_id: pathname.split('/').at(-2),
        group_id: new URL(req.url).searchParams.get('group_id'),
        group_name: 'Finance',
        is_everyone: false,
        items: [],
        everything_areas: [],
        truncated: {},
        area_counts: {},
        unresolved_areas: [],
        other_access: [],
        owner_only_connections: [],
        flags: [],
        severity: 'review',
        severity_reasons: [],
        why: null,
        summary: {
          who: { people: 2, group_name: 'Finance', is_everyone: false },
          whose_login: {
            owner_connections: [],
            each_person: false,
            shared_connections: [],
            known: true,
          },
          can_change: [],
          new_access: {
            new_count: 0,
            has_count: 0,
            total_count: 0,
            memory_count: 0,
            unchecked_count: 0,
            open_ended: false,
            open_areas: [],
          },
        },
      })
    if (req.method === 'PATCH' && pathname.startsWith('/api/admin/share-requests/')) {
      const id = pathname.split('/').pop()!
      decided.push(id)
      pending = pending.filter((p) => p.request_id !== id)
      return json({ id })
    }
    return json({ detail: `unhandled ${req.method} ${pathname}` }, 500)
  })
})
afterEach(() => {
  document.removeEventListener(CHANGED, onChanged)
  vi.unstubAllGlobals()
})

function mountIsland() {
  const host = document.createElement('div')
  document.body.appendChild(host)
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <ShareRequestReviewIsland mount={host} api={createApiClient('', 'http://localhost')} />
    </QueryClientProvider>,
  )
  return host
}

const openRequest = (requestId: string, agentId?: string) =>
  act(() => {
    document.dispatchEvent(new CustomEvent(OPEN, { detail: { requestId, agentId } }))
  })

describe('ShareRequestReviewIsland', () => {
  it('marks its mount ready and fetches nothing until a review is asked for', async () => {
    const host = mountIsland()
    await waitFor(() => expect(host.dataset.ready).toBe('1'))
    expect(inventoryReads).toBe(0)
  })

  it('opens the Requests tab review for the asked request', async () => {
    mountIsland()
    await openRequest('r1')
    const panel = await screen.findByRole('dialog')
    expect(within(panel).getByText(/wants to share it with/)).toBeInTheDocument()
    expect(within(panel).getByText('Finance')).toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: /^Approve/ })).toBeInTheDocument()
  })

  it('tells the host after a decision so Access can re-read what it shows', async () => {
    mountIsland()
    await openRequest('r1')
    const panel = await screen.findByRole('dialog')
    await userEvent.click(within(panel).getByRole('button', { name: /^Approve/ }))
    const confirm = (await screen.findAllByRole('dialog')).at(-1)!
    await userEvent.click(within(confirm).getByRole('button', { name: 'Approve' }))
    await waitFor(() => expect(decided).toEqual(['r1']))
    await waitFor(() => expect(changes.length).toBe(1))
  })

  it('says so, and opens nothing, when the request was decided since Access loaded', async () => {
    mountIsland()
    pending = []
    await openRequest('r1')
    await waitFor(() => expect(toasts).toContain('That request was already decided or withdrawn.'))
    expect(changes.length).toBe(1)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('closes after a decision instead of moving to another group', async () => {
    pending = [request('r1', 'Finance'), request('r2', 'Sales')]
    mountIsland()
    await openRequest('r1')
    const panel = await screen.findByRole('dialog')
    await userEvent.click(within(panel).getByRole('button', { name: /^Approve/ }))
    const confirm = (await screen.findAllByRole('dialog')).at(-1)!
    await userEvent.click(within(confirm).getByRole('button', { name: 'Approve' }))
    await waitFor(() => expect(decided).toEqual(['r1']))
    await waitFor(() => expect(screen.queryByRole('button', { name: /^Approve/ })).toBeNull())
  })

  it('does not offer the agent’s other waiting groups', async () => {
    pending = [request('r1', 'Finance'), request('r2', 'Sales')]
    mountIsland()
    await openRequest('r1')
    await screen.findByRole('dialog')
    expect(screen.queryByText('Also waiting for this agent')).toBeNull()
  })

  it('says who decided a request that is no longer waiting', async () => {
    mountIsland()
    pending = []
    history = [{ id: 'r1', status: 'approved', decided_by_email: 'ada@example.com' }]
    await openRequest('r1', 'a1')
    await waitFor(() => expect(toasts).toContain('Already approved by ada@example.com.'))
  })

  it('says the owner withdrew it', async () => {
    mountIsland()
    pending = []
    history = [{ id: 'r1', status: 'withdrawn', decided_by_email: null }]
    await openRequest('r1', 'a1')
    await waitFor(() => expect(toasts).toContain('The owner withdrew this request.'))
  })

  it('Escape in the Decline step closes only that step and keeps the review', async () => {
    mountIsland()
    await openRequest('r1')
    const panel = await screen.findByRole('dialog')
    await userEvent.click(within(panel).getByRole('button', { name: /^Decline/ }))
    await screen.findByText(/Decline sharing/)
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByText(/Decline sharing/)).toBeNull())
    expect(screen.getByRole('button', { name: /^Approve/ })).toBeInTheDocument()
  })

  it('does not call a request decided when the queue could not be read', async () => {
    mountIsland()
    queueUnreadable = true
    await openRequest('r1')
    await waitFor(() => expect(toasts).toContain('Couldn’t load the request. Try again.'))
    expect(toasts).not.toContain('That request was already decided or withdrawn.')
    expect(changes.length).toBe(0)
  })

  it('reads the queue fresh on every open, not from the first one', async () => {
    mountIsland()
    await openRequest('r1')
    await screen.findByRole('dialog')
    await userEvent.keyboard('{Escape}')
    pending = []
    await openRequest('r1')
    await waitFor(() => expect(toasts).toContain('That request was already decided or withdrawn.'))
    expect(inventoryReads).toBeGreaterThanOrEqual(2)
  })
})
