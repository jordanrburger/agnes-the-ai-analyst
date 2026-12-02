import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { FRAME_GRACE_MS, isAnswering, useAnswering, useFrameGrace } from './useAnswering'

describe('isAnswering', () => {
  it('flags only a running app that did not respond', () => {
    expect(isAnswering({ state: 'running', ready: false })).toBe(false)
    expect(isAnswering({ state: 'running', ready: true })).toBe(true)
    expect(isAnswering({ state: 'deploying', ready: false })).toBe(true)
    expect(isAnswering(undefined)).toBeNull()
  })

  it('does not flag an app when Agnes could not reach the service that runs it', () => {
    expect(isAnswering({ state: 'running', ready: false, checked: false })).toBeNull()
  })
})

describe('useFrameGrace', () => {
  afterEach(() => vi.useRealTimers())

  it('shields a loading frame only for the grace period, and restarts on a new load', () => {
    vi.useFakeTimers()
    const onExpire = vi.fn()
    const { result, rerender } = renderHook(({ start }) => useFrameGrace(start, onExpire), {
      initialProps: { start: null as number | null },
    })
    expect(result.current).toBe(false)

    rerender({ start: Date.now() })
    expect(result.current).toBe(true)
    act(() => vi.advanceTimersByTime(FRAME_GRACE_MS))
    expect(result.current).toBe(false)
    expect(onExpire).toHaveBeenCalledTimes(1)

    rerender({ start: Date.now() + 1 })
    expect(result.current).toBe(true)
    rerender({ start: null })
    expect(result.current).toBe(false)
  })
})

describe('useAnswering recheck', () => {
  afterEach(() => vi.useRealTimers())

  it('ignores the earlier silence until a fresh check answers', async () => {
    vi.useFakeTimers()
    const silent = { state: 'running', ready: false, checked: true }
    const readiness = vi.fn().mockResolvedValue(silent)
    const queryClient = new QueryClient()
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    )
    const { result } = renderHook(() => useAnswering({ readiness }, 'app', true), { wrapper })
    await act(() => vi.advanceTimersByTimeAsync(5000))
    expect(result.current.answering).toBe(false)

    readiness.mockResolvedValue({ state: 'running', ready: true, checked: true })
    act(() => result.current.recheck())
    expect(result.current.answering).toBeNull()
    await act(() => vi.advanceTimersByTimeAsync(10))
    expect(result.current.answering).toBe(true)
  })
})
