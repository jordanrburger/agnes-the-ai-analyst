import { Extension, type Editor } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import { Plugin, PluginKey, type EditorState } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import { wordDiff } from '../../patterns/lineDiff'
import { flatten } from './highlight'

export interface AgnesMarks {
  set: DecorationSet
  count: number
  at: number
}

export const agnesMarksKey = new PluginKey<AgnesMarks>('agnesChangeMarks')

const NONE: AgnesMarks = { set: DecorationSet.empty, count: 0, at: -1 }

export interface TextChange {
  from: number
  to: number
  removed: string
}

export function textChanges(before: string, after: string): TextChange[] {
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
  const oldEnd = before.length - tail
  const steps = wordDiff(before.slice(head, oldEnd), after.slice(head, end))
  if (!steps) return [{ from: head, to: end, removed: before.slice(head, oldEnd).trim() }]
  const out: TextChange[] = []
  let at = head
  let open: TextChange | null = null
  for (const step of steps) {
    const blank = !step.text.trim()
    if (step.kind === 'same') {
      if (!blank && open) {
        out.push(open)
        open = null
      }
      at += step.text.length
    } else if (step.kind === 'added') {
      if (!blank) {
        open ??= { from: at, to: at, removed: '' }
        if (open.to === open.from) open.from = at
        open.to = at + step.text.length
      }
      at += step.text.length
    } else if (!blank) {
      open ??= { from: at, to: at, removed: '' }
      open.removed = open.removed ? `${open.removed} ${step.text}` : step.text
    }
  }
  if (open) out.push(open)
  return out
}

export function changedRanges(before: string, after: string): Array<[number, number]> {
  return textChanges(before, after)
    .filter((change) => change.to > change.from)
    .map((change) => [change.from, change.to])
}

function removedWidget(text: string): () => HTMLElement {
  return () => {
    const del = document.createElement('del')
    del.className = 'agnes-change-del'
    del.textContent = text
    del.contentEditable = 'false'
    return del
  }
}

export function changeDecorations(before: PmNode, after: PmNode): Decoration[] {
  const flat = flatten(after)
  const last = flat.at.at(-1)
  const end = last === undefined ? 0 : last + 1
  return textChanges(flatten(before).text, flat.text).flatMap((change, index) => {
    const marks: Decoration[] = []
    const from = flat.at[change.from] ?? end
    if (change.removed)
      marks.push(
        Decoration.widget(from, removedWidget(change.removed), {
          side: -1,
          change: index,
          ignoreSelection: true,
        }),
      )
    const upto = change.to > change.from ? flat.at[change.to - 1] : undefined
    if (upto !== undefined && upto + 1 > from)
      marks.push(
        Decoration.inline(from, upto + 1, { class: 'agnes-change-mark' }, { change: index }),
      )
    return marks
  })
}

const changeOf = (mark: Decoration) => (mark.spec as { change?: number }).change

export function agnesChangeCount(state: EditorState): number {
  return agnesMarksKey.getState(state)?.count ?? 0
}

function scrollToPos(editor: Editor, pos: number): void {
  const found = editor.view.domAtPos(pos)
  const node = found.node instanceof Element ? found.node : found.node.parentElement
  node?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
}

export function stepAgnesChange(editor: Editor, dir: 1 | -1): void {
  const shown = agnesMarksKey.getState(editor.state)
  if (editor.isDestroyed || !shown || shown.count === 0) return
  const at = (((shown.at + dir) % shown.count) + shown.count) % shown.count
  editor.view.dispatch(editor.state.tr.setMeta(agnesMarksKey, { ...shown, at }))
  const first = shown.set
    .find()
    .filter((mark) => changeOf(mark) === at)
    .sort((a, b) => a.from - b.from)[0]
  if (first) scrollToPos(editor, first.from)
}

export function pendingChanges(base: PmNode, doc: PmNode): number {
  return textChanges(flatten(base).text, flatten(doc).text).length
}

export function showChanges(editor: Editor, base: PmNode, focus: PmNode | null = null): number {
  if (editor.isDestroyed) return 0
  const marks = changeDecorations(base, editor.state.doc)
  const count = new Set(marks.map(changeOf)).size
  const set = DecorationSet.create(editor.state.doc, marks)
  editor.view.dispatch(editor.state.tr.setMeta(agnesMarksKey, { set, count, at: -1 }))
  if (focus) {
    const flat = flatten(editor.state.doc)
    const first = textChanges(flatten(focus).text, flat.text)[0]
    const pos = first ? flat.at[first.from] : undefined
    if (pos !== undefined) scrollToPos(editor, pos)
  }
  return count
}

export function markAgnesChanges(editor: Editor, before: PmNode): void {
  showChanges(editor, before, before)
}

export function clearAgnesChanges(editor: Editor): void {
  if (editor.isDestroyed || agnesChangeCount(editor.state) === 0) return
  editor.view.dispatch(editor.state.tr.setMeta(agnesMarksKey, NONE))
}

export const AgnesChangeMarks = Extension.create({
  name: 'agnesChangeMarks',

  addProseMirrorPlugins() {
    return [
      new Plugin<AgnesMarks>({
        key: agnesMarksKey,
        state: {
          init: () => NONE,
          apply(tr, value) {
            const meta = tr.getMeta(agnesMarksKey) as AgnesMarks | undefined
            if (meta !== undefined) return meta
            if (!tr.docChanged || value.count === 0) return value
            return { ...value, set: value.set.map(tr.mapping, tr.doc) }
          },
        },
        props: {
          decorations(state) {
            return agnesMarksKey.getState(state)?.set
          },
        },
      }),
    ]
  },
})
