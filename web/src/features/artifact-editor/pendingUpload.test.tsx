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

  it('inserts nothing when the person deleted the placeholder before the upload finished', () => {
    beginPending(editor, 'u1', 'shot.png')
    editor.commands.setContent('Hello\n', { contentType: 'markdown' })
    settlePending(editor, 'u1', { image: { src: MARKER, alt: 'shot' } })
    expect(serializeBody(editor)).not.toContain('agnes-asset')
  })

  it('keeps the text that was selected and adds nothing to it when the upload fails', () => {
    editor.commands.selectAll()
    beginPending(editor, 'u1', 'shot.png')
    settlePending(editor, 'u1', null)
    expect(serializeBody(editor)).toContain('Hello')
  })

  it('leaves no placeholder behind when the finished insert is undone and redone', () => {
    beginPending(editor, 'u1', 'shot.png')
    settlePending(editor, 'u1', { image: { src: MARKER, alt: 'shot' } })
    editor.commands.undo()
    expect(JSON.stringify(editor.getJSON())).not.toContain('assetPending')
    expect(serializeBody(editor)).not.toContain('agnes-asset')
    editor.commands.redo()
    expect(JSON.stringify(editor.getJSON())).not.toContain('assetPending')
    expect(serializeBody(editor)).toContain(MARKER)
  })

  it('makes the finished insert its own undo step, apart from the typing around it', () => {
    editor.commands.insertContentAt(editor.state.doc.content.size - 1, ' one')
    beginPending(editor, 'u1', 'shot.png')
    settlePending(editor, 'u1', { image: { src: MARKER, alt: 'shot' } })
    editor.commands.insertContentAt(editor.state.doc.content.size - 1, ' two')
    editor.commands.undo()
    expect(serializeBody(editor)).toContain(MARKER)
    expect(serializeBody(editor)).not.toContain('two')
    editor.commands.undo()
    expect(serializeBody(editor)).not.toContain(MARKER)
    expect(serializeBody(editor)).toContain('one')
  })

  it('is removed without a trace when the upload fails', () => {
    beginPending(editor, 'u1', 'shot.png')
    settlePending(editor, 'u1', null)
    expect(JSON.stringify(editor.getJSON())).not.toContain('assetPending')
  })

  it('keeps the width of a resized asset image when it is copied as HTML', () => {
    editor.commands.setContent(`![a](${MARKER}){width=40%}\n`, { contentType: 'markdown' })
    const img = editor.view.dom.querySelector('img[alt="a"]') as HTMLImageElement
    expect(img.style.width).toBe('40%')
    const copy = document.createElement('div')
    copy.innerHTML = editor.getHTML()
    expect((copy.querySelector('img') as HTMLImageElement).style.width).toBe('40%')
  })

  it('shows the placeholder text instead of a broken image when the preview fails', () => {
    editor.commands.setContent(`![chart](${MARKER})\n`, { contentType: 'markdown' })
    const img = editor.view.dom.querySelector('img[alt="chart"]') as HTMLImageElement
    img.dispatchEvent(new Event('error'))
    expect(editor.view.dom.querySelector('img[alt="chart"]')).toBeNull()
    expect(editor.view.dom.textContent).toContain('chart')
  })
})
