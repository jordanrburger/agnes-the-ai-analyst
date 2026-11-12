import { fireEvent, render } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { FramedPage, isEmbeddedPage } from './FramedPage'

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

  it('leaves a dialog open over the page alone when the page takes focus back', () => {
    const frame = renderFrame()
    const behindDialog = frame.parentElement
    if (!behindDialog) throw new Error('no wrapper')
    behindDialog.setAttribute('aria-hidden', 'true')
    const seen = vi.fn()
    document.addEventListener('pointerdown', seen)
    frame.focus()
    window.dispatchEvent(new Event('blur'))
    document.removeEventListener('pointerdown', seen)
    expect(seen).not.toHaveBeenCalled()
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

  it('reports an unconfirmed failure when the frame is blocked rather than denied', () => {
    const onUnavailable = vi.fn()
    const view = render(
      <FramedPage
        src="about:blank"
        title="Item"
        onLocation={vi.fn()}
        onEscape={vi.fn()}
        onUnavailable={onUnavailable}
      />,
    )
    const frame = view.container.querySelector('iframe')
    if (!frame) throw new Error('no frame')
    fireEvent.load(frame)
    expect(onUnavailable).toHaveBeenCalledWith(false)
  })

  it('passes a save inside the page on to the Inbox', () => {
    const onChanged = vi.fn()
    const view = render(
      <FramedPage
        src="about:blank"
        title="Item"
        onLocation={vi.fn()}
        onEscape={vi.fn()}
        onUnavailable={vi.fn()}
        onChanged={onChanged}
      />,
    )
    const frame = view.container.querySelector('iframe')
    window.dispatchEvent(
      new MessageEvent('message', {
        data: { type: 'agnes:embedded-changed' },
        origin: window.location.origin,
        source: frame?.contentWindow ?? null,
      }),
    )
    window.dispatchEvent(
      new MessageEvent('message', {
        data: { type: 'agnes:embedded-changed' },
        origin: 'https://elsewhere.test',
        source: frame?.contentWindow ?? null,
      }),
    )
    expect(onChanged).toHaveBeenCalledTimes(1)
  })

  it('treats a page that finds its record missing or refused as unavailable', () => {
    const onUnavailable = vi.fn()
    const view = render(
      <FramedPage
        src="about:blank"
        title="Item"
        onLocation={vi.fn()}
        onEscape={vi.fn()}
        onUnavailable={onUnavailable}
      />,
    )
    const frame = view.container.querySelector('iframe')
    window.dispatchEvent(
      new MessageEvent('message', {
        data: { type: 'agnes:embedded-unavailable' },
        origin: window.location.origin,
        source: frame?.contentWindow ?? null,
      }),
    )
    expect(onUnavailable).toHaveBeenCalledWith(true)
  })

  it('treats an error page in the frame as unavailable', () => {
    const frame = renderFrame()
    const doc = frame.contentDocument
    if (!doc) throw new Error('no document')
    doc.documentElement.dataset.embedded = 'pane'
    expect(isEmbeddedPage(frame)).toBe(true)
    const meta = doc.createElement('meta')
    meta.name = 'agnes-page-error'
    meta.content = '404'
    doc.head.appendChild(meta)
    expect(isEmbeddedPage(frame)).toBe(false)
  })
})
