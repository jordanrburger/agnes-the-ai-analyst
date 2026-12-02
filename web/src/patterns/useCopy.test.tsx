import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { toast } from './toast'
import { COPY_BLOCKED, copyText, copyTitledLink, titledLinkHtml, useCopy } from './useCopy'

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

const READABLE = 'https://x.test/a/brisk-otter-lunar-plaza'

describe('titled link', () => {
  it('escapes the title and the address in the rich flavour', () => {
    const html = titledLinkHtml('https://x.test/?a=1&b="2"', '<img src=x onerror=alert(1)> & Q2')
    expect(html).toBe(
      '<a href="https://x.test/?a=1&amp;b=&quot;2&quot;">&lt;img src=x onerror=alert(1)&gt; &amp; Q2</a>',
    )
  })

  it('writes the titled link as rich text and the bare address as plain text', async () => {
    const write = vi.fn().mockResolvedValue(undefined)
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal(
      'ClipboardItem',
      class {
        constructor(public items: Record<string, Blob>) {}
      },
    )
    vi.stubGlobal('navigator', { ...window.navigator, clipboard: { write, writeText } })
    const copied = await copyTitledLink(READABLE, 'Q2 report', { copied: 'Link copied' })
    expect(copied).toBe(true)
    const [[items]] = write.mock.calls as [[{ items: Record<string, Blob> }[]]]
    const item = items[0]
    expect(await item?.items['text/html']?.text()).toBe(`<a href="${READABLE}">Q2 report</a>`)
    expect(await item?.items['text/plain']?.text()).toBe(READABLE)
    expect(writeText).not.toHaveBeenCalled()
    expect(toast.success).toHaveBeenCalledWith('Link copied')
  })

  it('falls back to the bare address without ClipboardItem', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    stubClipboard(writeText)
    vi.stubGlobal('ClipboardItem', undefined)
    await expect(copyTitledLink(READABLE, 'Q2 report')).resolves.toBe(true)
    expect(writeText).toHaveBeenCalledWith(READABLE)
  })
})
