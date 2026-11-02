import { Editor } from '@tiptap/core'
import { it } from 'vitest'
import { prepare, serializeBody, verifyRoundTrip } from './document'
import { editorExtensions } from './extensions'
const shapes = ['1. item\n   ```\n   1. command\n   ```\n', '1. item\n   ```\n   x\n   1. command\n   y\n   ```\n2. next\n', '1. first\n       ```\n10. second\n    more\n', '1. item\n   ```\n   code\n   ```\n2. next\n   more\n']
it('scratch', () => {
  for (const s of shapes) {
    const p = prepare(s)
    const ed = new Editor({ extensions: editorExtensions(), content: p.body, contentType: 'markdown' })
    const bad = verifyRoundTrip(ed, p.body, () => editorExtensions())
    console.log('IN ' + JSON.stringify(s) + '\nOUT ' + JSON.stringify(serializeBody(ed)) + '\nREFUSED ' + bad)
    ed.destroy()
  }
})
