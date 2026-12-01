import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { usePageScroll } from './usePageScroll'

const frames: HTMLIFrameElement[] = []

function frame(): HTMLIFrameElement {
  const node = document.createElement('iframe')
  document.body.appendChild(node)
  frames.push(node)
  return node
}

afterEach(() => {
  for (const node of frames.splice(0)) node.remove()
})

describe('usePageScroll restore', () => {
  it('sends the saved offset to the frame that became ready, not to the tracked reading frame', async () => {
    const reading = frame()
    const preview = frame()
    const toReading = vi.spyOn(reading.contentWindow!, 'postMessage')
    const toPreview = vi.spyOn(preview.contentWindow!, 'postMessage')
    const { result } = renderHook(() =>
      usePageScroll({ eligible: true, holding: false, onOffset: () => {} }),
    )
    await act(async () => {
      result.current.track(() => {})(reading)
      await Promise.resolve()
    })
    toReading.mockClear()
    act(() => result.current.restore(1200, preview))
    expect(toPreview).toHaveBeenCalledWith({ type: 'pub-scroll-to', y: 1200 }, '*')
    expect(toReading).not.toHaveBeenCalled()
  })
})
