import { EditorView } from '@codemirror/view'
import { act } from '@testing-library/react'

export function commentEditorView(element: HTMLElement) {
  const view = EditorView.findFromDOM(element)
  if (!view) throw new Error('not inside a comment editor')
  return view
}

export function typeComment(element: HTMLElement, text: string) {
  const view = commentEditorView(element)
  act(() => {
    const at = view.state.selection.main.head
    view.dispatch({ changes: { from: at, insert: text }, selection: { anchor: at + text.length } })
  })
}
