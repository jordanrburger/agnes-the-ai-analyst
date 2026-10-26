import { Editor } from '@tiptap/core'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { editorExtensions } from './extensions'

const PNG =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='

function widthOf(editor: Editor): unknown {
  let width: unknown
  editor.state.doc.descendants((node) => {
    if (node.type.name === 'image') width = node.attrs.width
  })
  return width
}

describe('resizing an image that is narrower than the column', () => {
  let editor: Editor
  let handle: HTMLButtonElement

  beforeEach(() => {
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (
      this: Element,
    ) {
      const width = this.querySelector(':scope > button[aria-label="Resize image"]') ? 400 : 1000
      return {
        width,
        height: 100,
        x: 0,
        y: 0,
        top: 0,
        left: 0,
        right: width,
        bottom: 100,
      } as DOMRect
    })
    const host = document.createElement('div')
    document.body.append(host)
    editor = new Editor({
      element: host,
      extensions: editorExtensions(),
      content: `text\n\n![a](${PNG})\n`,
      contentType: 'markdown',
    })
    handle = host.querySelector('button[aria-label="Resize image"]') as HTMLButtonElement
  })

  afterEach(() => {
    editor.destroy()
    vi.restoreAllMocks()
    document.body.innerHTML = ''
  })

  const drag = (to: number) => {
    const init = { bubbles: true, cancelable: true }
    handle.dispatchEvent(new MouseEvent('pointerdown', { ...init, clientX: 0 }))
    handle.dispatchEvent(new MouseEvent('pointermove', { ...init, clientX: to }))
    handle.dispatchEvent(new MouseEvent('pointerup', { ...init, clientX: to }))
  }

  it('saves an explicit 100% when dragged to the full column', () => {
    drag(600)
    expect(widthOf(editor)).toBe(100)
  })

  it('does not change anything on a click without movement', () => {
    const before = editor.state.doc
    drag(0)
    expect(editor.state.doc).toBe(before)
    expect(widthOf(editor)).toBeNull()
  })

  it('steps the arrow keys from the rendered percentage', () => {
    handle.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }))
    expect(widthOf(editor)).toBe(45)
  })

  it('steps down from the rendered percentage', () => {
    handle.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }))
    expect(widthOf(editor)).toBe(35)
  })
})
