import { render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ChatLayout } from './ChatLayout'
import type { SidePaneKind } from './useSidePane'

const stubWidth = (width: number) =>
  vi.stubGlobal(
    'matchMedia',
    (query: string) =>
      ({
        matches: Number(/max-width: (\d+)px/.exec(query)?.[1] ?? 0) >= width,
        media: query,
        addEventListener: () => {},
        removeEventListener: () => {},
      }) as unknown as MediaQueryList,
  )

const layout = (kind: SidePaneKind | null) => (
  <ChatLayout sideKind={kind} side={<p>pane</p>}>
    <p>chat</p>
  </ChatLayout>
)

const hold = () => document.documentElement.getAttribute('data-rail-hold')

beforeEach(() => {
  document.documentElement.dataset.look = 'next'
})

afterEach(() => {
  vi.unstubAllGlobals()
  document.documentElement.removeAttribute('data-rail-hold')
  delete document.documentElement.dataset.look
})

describe('ChatLayout rail fold', () => {
  it('folds the rail below 1280px while a preview is open and releases it on close', () => {
    stubWidth(1200)
    const view = render(layout('deck'))
    expect(hold()).toBe('collapsed')
    view.rerender(layout(null))
    expect(hold()).toBeNull()
  })

  it('keeps the fold while the open pane switches kinds', () => {
    stubWidth(1200)
    const view = render(layout('artifact'))
    view.rerender(layout('citation'))
    expect(hold()).toBe('collapsed')
    view.rerender(layout('app'))
    expect(hold()).toBe('collapsed')
  })

  it('leaves the rail alone for a detail pane, a wide screen, a phone and the current look', () => {
    const cases: [number, SidePaneKind, boolean][] = [
      [1200, 'citation', true],
      [1440, 'deck', true],
      [375, 'deck', true],
      [1200, 'deck', false],
    ]
    for (const [width, kind, nextLook] of cases) {
      if (nextLook) document.documentElement.dataset.look = 'next'
      else delete document.documentElement.dataset.look
      stubWidth(width)
      const view = render(layout(kind))
      expect(hold()).toBeNull()
      view.unmount()
    }
  })
})
