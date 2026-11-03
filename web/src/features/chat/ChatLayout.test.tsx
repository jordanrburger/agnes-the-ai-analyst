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

  it('keeps the rail as it is for a detail pane', () => {
    stubWidth(1200)
    render(layout('citation'))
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

  it('leaves the rail alone at 1280px and wider', () => {
    stubWidth(1440)
    render(layout('deck'))
    expect(hold()).toBeNull()
  })

  it('docks nothing on a phone and leaves the rail alone', () => {
    stubWidth(375)
    const view = render(layout('deck'))
    expect(hold()).toBeNull()
    expect(view.container.querySelector('[data-beside]')).toBeNull()
  })

  it('keeps the current look as it was', () => {
    delete document.documentElement.dataset.look
    stubWidth(1200)
    const view = render(layout('deck'))
    expect(hold()).toBeNull()
    expect(view.container.querySelector('[data-beside]')).toBeNull()
    expect(view.container.querySelector('.chat-layout__side')).toBeNull()
    expect(view.container.querySelector('#chat-side')).not.toBeNull()
  })
})
