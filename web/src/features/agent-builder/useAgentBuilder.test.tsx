import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { useAgentBuilder } from './useAgentBuilder'

vi.mock('@tanstack/react-router', () => ({ useNavigate: () => vi.fn() }))

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const CONTEXT = { viewer: { is_admin: true }, knowledge: [], plugins: [], connections: [] }

const othersAgent = (available: boolean) => ({
  id: 'a9',
  name: 'Dana’s agent',
  mine: false,
  card: { management: { edit: { available } } },
})

function serve(agent: unknown) {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(new Request(input, init).url).pathname
    if (path === '/api/v1/agent-builder/page-context') return json(CONTEXT)
    if (path === '/api/v1/agents/index') return json({ agents: [] })
    if (path === '/api/v1/agents/a9') return json(agent)
    return json({ detail: 'unhandled' }, 500)
  })
}

function open() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const api = createApiClient('csrf-test', 'http://localhost')
  return renderHook(() => useAgentBuilder(api, { open: 'a9' }), { wrapper })
}

describe('useAgentBuilder for an admin opening an agent they may not change', () => {
  const replace = vi.fn()
  beforeEach(() => {
    replace.mockReset()
    vi.stubGlobal('location', { ...window.location, replace })
  })
  afterEach(() => vi.unstubAllGlobals())

  it("sends them to the agent's row in Admin → Agents", async () => {
    serve(othersAgent(false))
    open()
    await waitFor(() => expect(replace).toHaveBeenCalledWith('/admin/agents#agent-a9'))
  })

  it('keeps the builder for an agent admins manage', async () => {
    serve(othersAgent(true))
    const { result } = open()
    await waitFor(() => expect(result.current.load.kind).toBe('ready'))
    expect(replace).not.toHaveBeenCalled()
  })
})
