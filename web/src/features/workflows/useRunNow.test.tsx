import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { useStartRun } from './useRunNow'

vi.mock('@tanstack/react-router', () => ({ useRouter: () => ({ navigate: vi.fn() }) }))
vi.mock('../../patterns/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { mutations: { retryDelay: 0 } } })
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

afterEach(() => vi.unstubAllGlobals())

describe('useStartRun', () => {
  it('sends the same idempotency key on a retry and a new one per start', async () => {
    const keys: string[] = []
    let failures = 1
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = new Request(input, init)
      const body = (await req.json()) as { idempotency_key: string }
      keys.push(body.idempotency_key)
      if (failures-- > 0) throw new TypeError('network')
      return new Response(JSON.stringify({ id: 'r1', created: true }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    })
    const api = createApiClient('csrf', 'http://localhost')
    const { result } = renderHook(() => useStartRun(api), { wrapper })

    act(() => result.current.start({ id: 'w1' }))
    await waitFor(() => expect(keys).toHaveLength(2))
    expect(keys[0]).toBeTruthy()
    expect(keys[1]).toBe(keys[0])
    await waitFor(() => expect(result.current.busy).toBe(false))

    act(() => result.current.start({ id: 'w1' }))
    await waitFor(() => expect(keys).toHaveLength(3))
    expect(keys[2]).not.toBe(keys[0])
  })
})
