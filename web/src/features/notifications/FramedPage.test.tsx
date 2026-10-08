import { fireEvent, render } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { FramedPage } from './FramedPage'

function renderFrame(onLoaded = vi.fn()) {
  const view = render(
    <FramedPage
      src="about:blank"
      title="Item"
      onLocation={vi.fn()}
      onEscape={vi.fn()}
      onUnavailable={vi.fn()}
      onLoaded={onLoaded}
    />,
  )
  const frame = view.container.querySelector('iframe')
  if (!frame) throw new Error('no frame')
  return frame
}

describe('FramedPage', () => {
  it('reports a click inside the page to the Inbox so open menus close', () => {
    const frame = renderFrame()
    const seen: string[] = []
    const record = (event: Event) => {
      if (event.target === frame) seen.push(event.type)
    }
    for (const type of ['pointerdown', 'mousedown', 'click'])
      document.addEventListener(type, record)
    frame.focus()
    window.dispatchEvent(new Event('blur'))
    for (const type of ['pointerdown', 'mousedown', 'click'])
      document.removeEventListener(type, record)
    expect(seen).toEqual(['pointerdown', 'mousedown', 'click'])
  })

  it('stays quiet when the window loses focus to something else', () => {
    renderFrame()
    const seen = vi.fn()
    document.addEventListener('pointerdown', seen)
    window.dispatchEvent(new Event('blur'))
    document.removeEventListener('pointerdown', seen)
    expect(seen).not.toHaveBeenCalled()
  })

  it('says when the page has loaded so the pane can drop its placeholder', () => {
    const onLoaded = vi.fn()
    const frame = renderFrame(onLoaded)
    fireEvent.load(frame)
    expect(onLoaded).toHaveBeenCalledTimes(1)
  })
})
