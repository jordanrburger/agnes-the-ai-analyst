import { Editor } from '@tiptap/core'
import { describe, expect, it, vi } from 'vitest'
import { editorExtensions } from './extensions'
import { commentMarksKey, locateQuote } from './highlight'

function make() {
  const element = document.createElement('div')
  document.body.appendChild(element)
  return new Editor({
    element,
    extensions: editorExtensions(),
    content: 'Book economy for flights under 6 hours.\n',
    contentType: 'markdown',
  })
}

function mark(editor: Editor, active: string | null = null) {
  const found = locateQuote(editor.state.doc, { exact: 'flights under 6 hours' })
  if (!found) throw new Error('quote not found')
  editor.view.dispatch(
    editor.state.tr.setMeta(commentMarksKey, { marks: [{ id: 'c1', ...found }], active }),
  )
}

describe('comment marks', () => {
  it('marks a commented passage and keeps it on the same words through edits', () => {
    const editor = make()
    try {
      mark(editor)
      const span = editor.view.dom.querySelector('[data-comment-id="c1"]')
      expect(span?.textContent).toBe('flights under 6 hours')
      editor.commands.insertContentAt(1, 'Please ')
      const after = editor.view.dom.querySelector('[data-comment-id="c1"]')
      expect(after?.textContent).toBe('flights under 6 hours')
    } finally {
      editor.destroy()
    }
  })

  it('opens the comment when its mark is clicked', () => {
    const editor = make()
    try {
      const onOpen = vi.fn()
      ;(
        editor.storage as unknown as { commentMarks: { onOpen: typeof onOpen } }
      ).commentMarks.onOpen = onOpen
      mark(editor)
      const span = editor.view.dom.querySelector('[data-comment-id="c1"]') as HTMLElement
      const pos = editor.view.posAtDOM(span, 0)
      editor.view.someProp('handleClick', (f) => f(editor.view, pos, { target: span } as never))
      expect(onOpen).toHaveBeenCalledWith('c1')
    } finally {
      editor.destroy()
    }
  })

  it('clears the marks when the panel closes', () => {
    const editor = make()
    try {
      mark(editor)
      editor.view.dispatch(editor.state.tr.setMeta(commentMarksKey, { marks: [], active: null }))
      expect(editor.view.dom.querySelector('[data-comment-id]')).toBeNull()
    } finally {
      editor.destroy()
    }
  })
})
