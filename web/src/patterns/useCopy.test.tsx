import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { toast } from './toast'
import { COPY_BLOCKED, copyText, useCopy } from './useCopy'

vi.mock('./toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

function stubClipboard(writeText: (value: string) => Promise<void>) {
  vi.stubGlobal('navigator', { ...window.navigator, clipboard: { writeText } })
}

describe('copy-confirms', () => {
  it('confirms a copy with a toast', async () => {
    stubClipboard(vi.fn().mockResolvedValue(undefined))
    await expect(copyText('abc', { copied: 'Link copied' })).resolves.toBe(true)
    expect(toast.success).toHaveBeenCalledWith('Link copied')
  })

  it('says how to recover when the clipboard is blocked', async () => {
    stubClipboard(vi.fn().mockRejectedValue(new Error('denied')))
    document.execCommand = vi.fn().mockReturnValue(false)
    await expect(copyText('abc')).resolves.toBe(false)
    expect(toast.error).toHaveBeenCalledWith(COPY_BLOCKED, { description: 'abc' })
  })

  it('lets useCopy confirm in place and reset', async () => {
    vi.useFakeTimers()
    stubClipboard(vi.fn().mockResolvedValue(undefined))
    const { result } = renderHook(() => useCopy(1000))
    await act(() => result.current.copy('abc'))
    expect(result.current.copied).toBe(true)
    expect(toast.success).not.toHaveBeenCalled()
    act(() => vi.advanceTimersByTime(1000))
    expect(result.current.copied).toBe(false)
    vi.useRealTimers()
  })
})
