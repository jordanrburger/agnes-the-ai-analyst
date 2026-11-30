import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { usePageKnown } from './usePageKnown'

function mountFrame(): HTMLIFrameElement {
  const canvas = document.createElement('div')
  canvas.className = 'viewer-page__canvas'
  const frame = document.createElement('iframe')
  canvas.appendChild(frame)
  document.body.appendChild(canvas)
  return frame
}

function focusFrame(frame: HTMLIFrameElement) {
  frame.focus()
  window.dispatchEvent(new Event('blur'))
  act(() => {
    vi.advanceTimersByTime(1)
  })
}

describe('usePageKnown', () => {
  let frame: HTMLIFrameElement

  beforeEach(() => {
    vi.useFakeTimers()
    frame = mountFrame()
  })

  afterEach(() => {
    vi.useRealTimers()
    document.body.innerHTML = ''
  })

  it('knows the page Agnes loaded until the person works inside the app', () => {
    const { result } = renderHook(() => usePageKnown('cfo:control-room:0', true))
    expect(result.current.known).toBe(true)
    focusFrame(frame)
    expect(result.current.known).toBe(false)
  })

  it('knows the page again when Agnes loads one, including one visited before', () => {
    const { result, rerender } = renderHook(({ key }) => usePageKnown(key, true), {
      initialProps: { key: 'cfo:a:0' },
    })
    focusFrame(frame)
    expect(result.current.known).toBe(false)
    rerender({ key: 'cfo:b:0' })
    expect(result.current.known).toBe(true)
    rerender({ key: 'cfo:a:0' })
    expect(result.current.known).toBe(true)
  })

  it('takes focus out of the frame when Agnes loads a page, so the next click counts', () => {
    const { rerender } = renderHook(({ key }) => usePageKnown(key, true), {
      initialProps: { key: 'cfo:a:0' },
    })
    frame.focus()
    const blur = vi.spyOn(frame, 'blur')
    rerender({ key: 'cfo:b:0' })
    expect(blur).toHaveBeenCalled()
  })

  it('notices focus that reached the app without a blur, on the next check', () => {
    const { result } = renderHook(() => usePageKnown('cfo:a:0', true))
    frame.focus()
    act(() => {
      vi.advanceTimersByTime(1000)
    })
    expect(result.current.known).toBe(false)
  })

  it('loses the page when an agent command runs in the app', () => {
    const { result } = renderHook(() => usePageKnown('cfo:a:0', true))
    act(() => result.current.lost())
    expect(result.current.known).toBe(false)
  })

  it('does not watch while the app is not running', () => {
    const { result } = renderHook(() => usePageKnown('cfo:a:0', false))
    focusFrame(frame)
    expect(result.current.known).toBe(true)
  })
})
