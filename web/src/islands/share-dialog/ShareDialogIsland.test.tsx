import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { CLOSED, DECLINES_SEEN, OPEN, SAVED } from './events'
import { ShareDialogIsland } from './ShareDialogIsland'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const GROUPS = [
  { id: 'everyone', name: 'Everyone (workspace)', is_everyone: true },
  { id: 'g_cs', name: 'Customer Success', is_everyone: false },
  { id: 'g_fin', name: 'Finance', is_everyone: false },
]

let puts: unknown[]
let seen: unknown[]
let events: { name: string; detail: unknown }[]
const listen = (name: string) => (e: Event) =>
  events.push({ name, detail: (e as CustomEvent).detail })
const listeners = [SAVED, CLOSED, DECLINES_SEEN].map((name) => [name, listen(name)] as const)

beforeEach(() => {
  puts = []
  seen = []
  events = []
  for (const [name, fn] of listeners) document.addEventListener(name, fn)
  vi.stubGlobal('appToast', () => undefined)
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const { pathname } = new URL(req.url)
    if (req.method === 'GET' && pathname === '/api/sharing/groups') return json(GROUPS)
    if (req.method === 'GET' && pathname === '/api/sharing/agent/a1')
      return json({
        resource_type: 'agent',
        resource_id: 'a1',
        visibility: 'shared',
        group_ids: ['g_cs'],
        pending_group_ids: [],
        declined: [
          {
            group_id: 'everyone',
            group_name: 'Everyone',
            decided_by_name: 'Admin',
            decided_at: '2026-10-09T10:00:00Z',
            note: 'Too broad for now.',
          },
        ],
        locked_groups: [],
      })
    if (req.method === 'PUT' && pathname === '/api/sharing/agent/a1') {
      puts.push(await req.json())
      return json(
        {
          resource_type: 'agent',
          resource_id: 'a1',
          visibility: 'shared',
          group_ids: ['g_cs'],
          pending_group_ids: ['g_fin'],
        },
        202,
      )
    }
    if (req.method === 'POST' && pathname === '/api/sharing/agent/a1/declines/seen') {
      seen.push(await req.json())
      return json({ acknowledged: 1 })
    }
    return json({ detail: 'not stubbed' }, 404)
  })
})

afterEach(() => {
  for (const [name, fn] of listeners) document.removeEventListener(name, fn)
  vi.unstubAllGlobals()
})

function mount() {
  const host = document.createElement('div')
  document.body.appendChild(host)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <ShareDialogIsland mount={host} api={createApiClient('', 'http://localhost')} />
    </QueryClientProvider>,
  )
  return host
}

function openFor() {
  act(() => {
    document.dispatchEvent(
      new CustomEvent(OPEN, {
        detail: {
          resourceType: 'agent',
          resourceId: 'a1',
          title: 'Churn early-warning',
          approvalRequired: true,
        },
      }),
    )
  })
}

describe('ShareDialogIsland', () => {
  it('reports ready and opens on the host event with the current state', async () => {
    const host = mount()
    expect(host.dataset.ready).toBe('1')
    openFor()
    expect(await screen.findByText('Customer Success')).toBeInTheDocument()
    expect(screen.getByText('Declined')).toBeInTheDocument()
    expect(screen.getByText('Too broad for now.')).toBeInTheDocument()
    expect(screen.getByText('No changes yet.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  it('stages Remove with Undo, and saves only what is left', async () => {
    mount()
    openFor()
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Customer Success' }))
    expect(screen.getByText('Will lose access')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Undo Customer Success' }))
    expect(screen.getByText('No changes yet.')).toBeInTheDocument()
  })

  it('asks again with the reason still shown, sends the request and tells the host', async () => {
    mount()
    openFor()
    await userEvent.click(await screen.findByRole('button', { name: 'Ask again Everyone' }))
    expect(screen.getByText('Will ask again')).toBeInTheDocument()
    expect(screen.getByText('Too broad for now.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Send request' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts[0]).toMatchObject({ group_ids: ['g_cs', 'everyone'] })
    await waitFor(() => expect(events.map((e) => e.name)).toEqual([SAVED, CLOSED]))
    expect(events[0]?.detail).toMatchObject({
      resourceType: 'agent',
      resourceId: 'a1',
      queued: true,
    })
  })

  it('dismisses a decline right away and tells the host', async () => {
    mount()
    openFor()
    await userEvent.click(await screen.findByRole('button', { name: 'Dismiss Everyone' }))
    await waitFor(() => expect(seen).toEqual([{ group_id: 'everyone' }]))
    expect(events.map((e) => e.name)).toContain(DECLINES_SEEN)
    await waitFor(() => expect(screen.queryByText('Too broad for now.')).toBeNull())
  })

  it('asks before throwing away staged changes', async () => {
    mount()
    openFor()
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Customer Success' }))
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(await screen.findByText('Discard your changes?')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Discard' }))
    await waitFor(() => expect(events.map((e) => e.name)).toEqual([CLOSED]))
    expect(puts).toHaveLength(0)
  })
})
