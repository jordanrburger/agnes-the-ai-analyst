import { Extension, type Editor } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import { wordDiff } from '../../patterns/lineDiff'
import { flatten } from './highlight'

export const agnesMarksKey = new PluginKey<DecorationSet>('agnesChangeMarks')

const SHOWN_MS = 6000

export function changedRanges(before: string, after: string): Array<[number, number]> {
  if (before === after) return []
  const limit = Math.min(before.length, after.length)
  let head = 0
  while (head < limit && before[head] === after[head]) head++
  let tail = 0
  while (tail < limit - head && before[before.length - 1 - tail] === after[after.length - 1 - tail])
    tail++
  while (head > 0 && !/\s/.test(after[head - 1] ?? '')) head--
  while (tail > 0 && !/\s/.test(after[after.length - tail] ?? '')) tail--
  const end = after.length - tail
  const steps = wordDiff(before.slice(head, before.length - tail), after.slice(head, end))
  if (!steps) return end > head ? [[head, end]] : []
  const out: Array<[number, number]> = []
  let at = head
  for (const step of steps) {
    if (step.kind === 'removed') continue
    const next = at + step.text.length
    if (step.kind === 'added' && step.text.trim()) {
      const last = out.at(-1)
      if (last && !after.slice(last[1], at).trim()) last[1] = next
      else out.push([at, next])
    }
    at = next
  }
  return out
}

export function changeDecorations(before: PmNode, after: PmNode): Decoration[] {
  const flat = flatten(after)
  return changedRanges(flatten(before).text, flat.text).flatMap(([start, end]) => {
    const from = flat.at[start]
    const last = flat.at[end - 1]
    return from === undefined || last === undefined || last + 1 <= from
      ? []
      : [Decoration.inline(from, last + 1, { class: 'agnes-change-mark' })]
  })
}

const timers = new WeakMap<Editor, number>()

export function markAgnesChanges(editor: Editor, before: PmNode): void {
  if (editor.isDestroyed) return
  const marks = changeDecorations(before, editor.state.doc)
  const set = DecorationSet.create(editor.state.doc, marks)
  editor.view.dispatch(editor.state.tr.setMeta(agnesMarksKey, set))
  const old = timers.get(editor)
  if (old !== undefined) window.clearTimeout(old)
  timers.set(
    editor,
    window.setTimeout(() => {
      if (!editor.isDestroyed)
        editor.view.dispatch(editor.state.tr.setMeta(agnesMarksKey, DecorationSet.empty))
    }, SHOWN_MS),
  )
  const first = marks[0]
  if (!first) return
  const found = editor.view.domAtPos(first.from)
  const node = found.node instanceof Element ? found.node : found.node.parentElement
  node?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
}

export const AgnesChangeMarks = Extension.create({
  name: 'agnesChangeMarks',

  addProseMirrorPlugins() {
    return [
      new Plugin<DecorationSet>({
        key: agnesMarksKey,
        state: {
          init: () => DecorationSet.empty,
          apply(tr, value) {
            const meta = tr.getMeta(agnesMarksKey) as DecorationSet | undefined
            if (meta !== undefined) return meta
            return tr.docChanged ? value.map(tr.mapping, tr.doc) : value
          },
        },
        props: {
          decorations(state) {
            return agnesMarksKey.getState(state)
          },
          handleKeyDown(view) {
            const shown = agnesMarksKey.getState(view.state)
            if (shown && shown !== DecorationSet.empty && shown.find().length > 0)
              view.dispatch(view.state.tr.setMeta(agnesMarksKey, DecorationSet.empty))
            return false
          },
        },
      }),
    ]
  },
})
