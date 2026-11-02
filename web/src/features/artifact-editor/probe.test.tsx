import { Editor } from '@tiptap/core'
import { it } from 'vitest'
import { serializeBody } from './document'
import { editorExtensions } from './extensions'

it('probe', () => {
  const src = '- item\n\n  1. nested\n\n     \\[\n     x\n     \\]\n'
  const editor = new Editor({ extensions: editorExtensions(), content: src, contentType: 'markdown' })
  console.log('JSON', JSON.stringify(editor.getJSON()))
  const written = serializeBody(editor)
  console.log('WRITTEN', JSON.stringify(written))
  const again = new Editor({ extensions: editorExtensions(), content: written, contentType: 'markdown' })
  console.log('JSON2', JSON.stringify(again.getJSON()))
})
