// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { defaultSpendPeriod, useSpendPeriod } from './spend'

afterEach(() => vi.useRealTimers())

describe('spend period', () => {
  it('covers the last 30 UTC days including today', () => {
    expect(defaultSpendPeriod(new Date('2026-10-04T23:59:00Z'))).toEqual({
      since: '2026-09-05',
      until: '2026-10-05',
    })
  })

  it('rolls over at UTC midnight without a reload', () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-10-04T23:59:30Z'))
    const { result } = renderHook(() => useSpendPeriod())
    expect(result.current.until).toBe('2026-10-05')
    act(() => {
      vi.advanceTimersByTime(60_000)
    })
    expect(result.current).toEqual({ since: '2026-09-06', until: '2026-10-06' })
  })
})
