import { Editor } from '@tiptap/core'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { serializeBody } from './document'
import { editorExtensions } from './extensions'
import { beginPending, settlePending } from './pendingUpload'

const SHA = 'b'.repeat(64)
const MARKER = `agnes-asset:${SHA}`

describe('an upload placeholder in the editor', () => {
  let editor: Editor

  beforeEach(() => {
    const host = document.createElement('div')
    document.body.append(host)
    editor = new Editor({
      element: host,
      extensions: editorExtensions({ getArtifactId: () => 'art1' }),
      content: 'Hello\n',
      contentType: 'markdown',
    })
  })

  afterEach(() => {
    editor.destroy()
    document.body.innerHTML = ''
  })

  it('is replaced by the image and never reaches the Markdown while it waits', () => {
    beginPending(editor, 'u1', 'shot.png')
    expect(serializeBody(editor)).not.toContain('shot')
    settlePending(editor, 'u1', { image: { src: MARKER, alt: 'shot' } })
    expect(serializeBody(editor)).toContain(`![shot](${MARKER})`)
  })

  it('inserts nothing when the person undid the paste before the upload finished', () => {
    beginPending(editor, 'u1', 'shot.png')
    editor.commands.undo()
    settlePending(editor, 'u1', { image: { src: MARKER, alt: 'shot' } })
    expect(serializeBody(editor)).not.toContain('agnes-asset')
  })

  it('is removed without a trace when the upload fails', () => {
    beginPending(editor, 'u1', 'shot.png')
    settlePending(editor, 'u1', null)
    expect(JSON.stringify(editor.getJSON())).not.toContain('assetPending')
  })

  it('keeps the width of a resized asset image when it is copied as HTML', () => {
    editor.commands.setContent(`![a](${MARKER}){width=40%}\n`, { contentType: 'markdown' })
    expect(editor.getHTML()).toMatch(/width:\s*40%/)
  })

  it('shows the placeholder text instead of a broken image when the preview fails', () => {
    editor.commands.setContent(`![chart](${MARKER})\n`, { contentType: 'markdown' })
    const img = editor.view.dom.querySelector('img[alt="chart"]') as HTMLImageElement
    img.dispatchEvent(new Event('error'))
    expect(img.style.display).toBe('none')
    expect(editor.view.dom.textContent).toContain('Image not available: chart')
  })
})
