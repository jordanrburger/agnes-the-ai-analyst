import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { FRAME_GRACE_MS, isAnswering, useFrameGrace } from './useAnswering'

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
    const { result, rerender } = renderHook(({ start }) => useFrameGrace(start), {
      initialProps: { start: null as number | null },
    })
    expect(result.current).toBe(false)

    rerender({ start: Date.now() })
    expect(result.current).toBe(true)
    act(() => vi.advanceTimersByTime(FRAME_GRACE_MS))
    expect(result.current).toBe(false)

    rerender({ start: Date.now() + 1 })
    expect(result.current).toBe(true)
    rerender({ start: null })
    expect(result.current).toBe(false)
  })
})
