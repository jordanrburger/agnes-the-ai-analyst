import { act, cleanup, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Segmented } from './Segmented'

const tabs = () => (
  <Segmented type="single" aria-label="View" value="a">
    <Segmented.Item value="a">A</Segmented.Item>
    <Segmented.Item value="b">B</Segmented.Item>
  </Segmented>
)

const watched = (spy: { mock: { calls: unknown[][] } }) =>
  spy.mock.calls.filter(([target]) => target !== document.documentElement).length

beforeEach(() => {
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      disconnect() {}
    },
  )
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  delete document.documentElement.dataset.look
})

describe('GooPill', () => {
  it('watches nothing in the classic look', () => {
    const spy = vi.spyOn(MutationObserver.prototype, 'observe')
    render(tabs())
    expect(watched(spy)).toBe(0)
  })

  it('starts watching its strip once the look turns next', async () => {
    const spy = vi.spyOn(MutationObserver.prototype, 'observe')
    render(tabs())
    await act(async () => {
      document.documentElement.dataset.look = 'next'
      await Promise.resolve()
    })
    expect(watched(spy)).toBe(1)
  })
})
