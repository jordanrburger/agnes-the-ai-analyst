import { renderHook } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { useRecordOpen } from './recentlyOpened'

const on = () => true

describe('useRecordOpen', () => {
  it('records again when Back returns to an artifact', () => {
    const record = vi.fn().mockResolvedValue(undefined)
    renderHook(() => useRecordOpen('art-a', 'entry-a', true, record, on)).unmount()
    renderHook(() => useRecordOpen('art-b', 'entry-b', true, record, on)).unmount()
    renderHook(() => useRecordOpen('art-a', 'entry-a', true, record, on))
    expect(record.mock.calls.map(([id]) => id)).toEqual(['art-a', 'art-b', 'art-a'])
  })

  it('records once while the same page stays open', () => {
    const record = vi.fn().mockResolvedValue(undefined)
    const view = renderHook(({ key }) => useRecordOpen('art-stay', key, true, record, on), {
      initialProps: { key: 'entry-1' },
    })
    view.rerender({ key: 'entry-1' })
    view.rerender({ key: 'entry-1' })
    expect(record).toHaveBeenCalledTimes(1)
    view.rerender({ key: 'entry-2' })
    expect(record).toHaveBeenCalledTimes(2)
  })

  it('waits for the page to load and for the switch', () => {
    const record = vi.fn().mockResolvedValue(undefined)
    const view = renderHook(
      ({ loaded }) => useRecordOpen('art-wait', 'entry-w', loaded, record, on),
      {
        initialProps: { loaded: false },
      },
    )
    expect(record).not.toHaveBeenCalled()
    view.rerender({ loaded: true })
    expect(record).toHaveBeenCalledTimes(1)
    renderHook(() => useRecordOpen('art-off', 'entry-o', true, record, () => false))
    expect(record).toHaveBeenCalledTimes(1)
  })
})
