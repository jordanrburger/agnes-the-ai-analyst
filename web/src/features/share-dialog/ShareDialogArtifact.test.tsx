import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { ShareDialog } from './ShareDialog'

vi.mock('../../patterns/toast', async (original) => ({
  ...(await original<typeof import('../../patterns/toast')>()),
  toast: vi.fn(),
}))

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

let calls: { method: string; path: string; body: unknown }[]

beforeEach(() => {
  calls = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const { pathname } = new URL(req.url)
    if (req.method === 'GET' && pathname === '/api/sharing/groups')
      return json([{ id: 'g_fin', name: 'Finance', is_everyone: false }])
    if (req.method === 'GET' && pathname === '/api/sharing/artifact/p1')
      return json({
        resource_type: 'artifact',
        resource_id: 'p1',
        group_ids: ['g_fin'],
        levels: { g_fin: 'manage' },
        audience: 'everyone',
        users: [{ user_id: 'u1', email: 'ann@example.com', name: 'Ann', level: 'read' }],
      })
    if (req.method === 'GET' && pathname === '/api/artifacts/p1/reads')
      return json({
        summary: { total: 2 },
        readers: [{ name: 'Tom Berg', kind: 'user', last_read_at: '2026-10-20T10:00:00Z' }],
      })
    if (req.method !== 'GET') {
      calls.push({ method: req.method, path: pathname, body: await req.json() })
      return json({ resource_type: 'artifact', resource_id: 'p1', group_ids: ['g_fin'] })
    }
    return json({ detail: 'not stubbed' }, 404)
  })
})

afterEach(() => vi.unstubAllGlobals())

function mount() {
  const onSaved = vi.fn()
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <ShareDialog
        api={createApiClient('', 'http://localhost')}
        request={{
          resourceType: 'artifact',
          resourceId: 'p1',
          title: 'Q3 review',
          linkUrl: 'https://reader.example/p/x',
          publicLinks: false,
        }}
        onClose={vi.fn()}
        onSaved={onSaved}
        onDeclinesSeen={vi.fn()}
      />
    </QueryClientProvider>,
  )
  return { onSaved }
}

describe('ShareDialog for an artifact', () => {
  it('shows people, who can open the link, the link and who opened it', async () => {
    mount()
    expect(await screen.findByText('Ann')).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /Everyone signed in/ })).toBeChecked()
    expect(screen.queryByRole('radio', { name: /Anyone with the link/ })).not.toBeInTheDocument()
    expect(screen.getByText('https://reader.example/p/x')).toBeInTheDocument()
    expect(await screen.findByText('Tom Berg')).toBeInTheDocument()
  })

  it('saves a removed person and a narrower link in one Save', async () => {
    const user = userEvent.setup()
    const { onSaved } = mount()
    await user.click(await screen.findByRole('button', { name: 'Remove Ann' }))
    await user.click(screen.getByRole('radio', { name: /Only the people and groups/ }))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(calls[0]).toMatchObject({
      method: 'PUT',
      path: '/api/sharing/artifact/p1',
      body: { group_ids: ['g_fin'], users: [] },
    })
    expect(calls[1]).toEqual({
      method: 'PATCH',
      path: '/api/artifacts/p1',
      body: { instance_audience: 'shared' },
    })
  })
})
