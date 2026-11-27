import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../../api/client'
import { useStartRun } from './useRunNow'

const startRun = vi.fn()

vi.mock('./api', () => ({ workflowsApi: () => ({ startRun }) }))
vi.mock('@tanstack/react-router', () => ({ useRouter: () => ({ navigate: vi.fn() }) }))
vi.mock('../../patterns/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { mutations: { retryDelay: 0 } } })
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

describe('useStartRun', () => {
  beforeEach(() => startRun.mockReset())

  it('reuses one key across automatic retries and mints a new one per start', async () => {
    startRun
      .mockRejectedValueOnce(new TypeError('network'))
      .mockRejectedValueOnce(new TypeError('network'))
      .mockResolvedValue({ id: 'r1', created: true })
    const api = {} as ApiClient
    const { result } = renderHook(() => useStartRun(api), { wrapper })

    act(() => result.current.start({ id: 'w1' }))
    await waitFor(() => expect(startRun).toHaveBeenCalledTimes(3))
    const keys = startRun.mock.calls.map((call) => call[1])
    expect(new Set(keys).size).toBe(1)
    await waitFor(() => expect(result.current.busy).toBe(false))

    act(() => result.current.start({ id: 'w1' }))
    await waitFor(() => expect(startRun).toHaveBeenCalledTimes(4))
    expect(startRun.mock.calls[3]?.[1]).not.toBe(keys[0])
  })
})
