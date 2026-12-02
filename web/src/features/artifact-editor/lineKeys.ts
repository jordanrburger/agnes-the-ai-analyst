import { Extension } from '@tiptap/core'
import { TextSelection } from '@tiptap/pm/state'
import type { EditorView } from '@tiptap/pm/view'

export function lineEdge(view: EditorView, side: 'start' | 'end'): number | null {
  const { $head } = view.state.selection
  if (!$head.parent.isTextblock || $head.depth === 0) return null
  const start = $head.start()
  const end = $head.end()
  const fallback = side === 'start' ? start : end
  try {
    const coords = view.coordsAtPos($head.pos)
    const block = view.nodeDOM($head.before())
    if (!(block instanceof HTMLElement)) return fallback
    const rect = block.getBoundingClientRect()
    const hit = view.posAtCoords({
      left: side === 'start' ? rect.left + 1 : rect.right - 1,
      top: (coords.top + coords.bottom) / 2,
    })
    if (!hit) return fallback
    return Math.min(end, Math.max(start, hit.pos))
  } catch {
    return fallback
  }
}

const move = (view: EditorView, side: 'start' | 'end', extend: boolean) => {
  const pos = lineEdge(view, side)
  if (pos === null) return false
  const { state } = view
  const anchor = extend ? state.selection.anchor : pos
  view.dispatch(
    state.tr.setSelection(TextSelection.create(state.doc, anchor, pos)).scrollIntoView(),
  )
  return true
}

export const LineKeys = Extension.create({
  name: 'lineKeys',
  addKeyboardShortcuts() {
    const view = () => this.editor.view
    return {
      Home: () => move(view(), 'start', false),
      End: () => move(view(), 'end', false),
      'Shift-Home': () => move(view(), 'start', true),
      'Shift-End': () => move(view(), 'end', true),
    }
  },
})
