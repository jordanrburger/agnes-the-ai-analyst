import { renderHook } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { useRecordOpen } from './recentlyOpened'

const on = () => true

describe('useRecordOpen', () => {
  it('records once per navigation even when the page remounts', () => {
    const record = vi.fn().mockResolvedValue(undefined)
    const first = renderHook(() => useRecordOpen('art-remount', 'nav-1', true, record, on))
    first.unmount()
    renderHook(() => useRecordOpen('art-remount', 'nav-1', true, record, on))
    expect(record).toHaveBeenCalledTimes(1)
  })

  it('records again on a new navigation to the same artifact', () => {
    const record = vi.fn().mockResolvedValue(undefined)
    renderHook(() => useRecordOpen('art-again', 'nav-a', true, record, on)).unmount()
    renderHook(() => useRecordOpen('art-again', 'nav-b', true, record, on))
    expect(record).toHaveBeenCalledTimes(2)
  })

  it('waits for the page to load and for the switch', () => {
    const record = vi.fn().mockResolvedValue(undefined)
    const view = renderHook(({ loaded }) => useRecordOpen('art-wait', 'nav-w', loaded, record, on), {
      initialProps: { loaded: false },
    })
    expect(record).not.toHaveBeenCalled()
    view.rerender({ loaded: true })
    expect(record).toHaveBeenCalledTimes(1)
    renderHook(() => useRecordOpen('art-off', 'nav-o', true, record, () => false))
    expect(record).toHaveBeenCalledTimes(1)
  })
})
