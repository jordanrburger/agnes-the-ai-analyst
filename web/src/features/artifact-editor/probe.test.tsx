import { Editor } from '@tiptap/core'
import { it } from 'vitest'
import { serializeBody } from './document'
import { editorExtensions } from './extensions'

for (const src of ['1. item\n\n   \\[\n   x\n   \\]\n', '1. item\n\n   a \\* b \\[ c\n']) {
  it('probe ' + src, () => {
    const editor = new Editor({ extensions: editorExtensions(), content: src, contentType: 'markdown' })
    console.log('JSON', JSON.stringify(editor.getJSON()))
    console.log('WRITTEN', JSON.stringify(serializeBody(editor)))
  })
}
