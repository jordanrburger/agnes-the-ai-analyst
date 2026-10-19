import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LoadMoreOnScroll } from './LoadMoreOnScroll'

type Callback = (entries: { isIntersecting: boolean }[]) => void

let observed: Callback | null = null

class FakeObserver {
  constructor(callback: Callback) {
    observed = callback
  }
  observe() {}
  disconnect() {}
}

afterEach(() => {
  observed = null
  vi.unstubAllGlobals()
})

describe('LoadMoreOnScroll', () => {
  it('loads the next page when it scrolls into view, and again while it stays there', () => {
    vi.stubGlobal('IntersectionObserver', FakeObserver)
    const onLoad = vi.fn()
    const { rerender } = render(<LoadMoreOnScroll busy={false} onLoad={onLoad} />)
    expect(onLoad).not.toHaveBeenCalled()
    act(() => observed?.([{ isIntersecting: true }]))
    expect(onLoad).toHaveBeenCalledTimes(1)
    rerender(<LoadMoreOnScroll busy onLoad={onLoad} />)
    expect(onLoad).toHaveBeenCalledTimes(1)
    rerender(<LoadMoreOnScroll busy={false} onLoad={onLoad} />)
    expect(onLoad).toHaveBeenCalledTimes(2)
    act(() => observed?.([{ isIntersecting: false }]))
    rerender(<LoadMoreOnScroll busy onLoad={onLoad} />)
    rerender(<LoadMoreOnScroll busy={false} onLoad={onLoad} />)
    expect(onLoad).toHaveBeenCalledTimes(2)
  })

  it('keeps a button for loading by hand', () => {
    vi.stubGlobal('IntersectionObserver', undefined)
    const onLoad = vi.fn()
    render(<LoadMoreOnScroll busy={false} onLoad={onLoad} />)
    fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
    expect(onLoad).toHaveBeenCalledTimes(1)
  })
})
