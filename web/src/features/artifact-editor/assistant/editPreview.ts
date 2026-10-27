import { Extension, type Editor } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import { SLIDE_BREAK_RULE_STYLE, SLIDE_BREAK_STYLE } from '../editorStyle'
import type { EditMark, EditPlace } from './blockEdit'

const PLACE_TEXT_CHARS = 300

interface PreviewState {
  marks: EditMark[]
  places: EditPlace[]
  focus: number | null
}

export const editPreviewKey = new PluginKey<PreviewState | null>('artifactAssistantEditPreview')

const MARK_STYLE: Record<EditMark['kind'], string> = {
  replace: 'background:var(--ds-primary-tint)',
  delete: 'background:var(--ds-accent-danger-bg);text-decoration:line-through',
  move: 'background:var(--ds-surface-sunken);opacity:var(--ds-disabled-opacity)',
}

const FOCUS_STYLE = 'outline:2px solid var(--ds-primary);outline-offset:2px'

function placeWidget(place: EditPlace): HTMLElement {
  const line = document.createElement('div')
  line.setAttribute('contenteditable', 'false')
  line.setAttribute('role', 'note')
  line.dataset.assistantEditPlace = 'true'
  line.style.cssText = `${SLIDE_BREAK_STYLE};flex-wrap:wrap`
  const rule = document.createElement('span')
  rule.style.cssText = SLIDE_BREAK_RULE_STYLE
  const label = document.createElement('span')
  label.textContent = place.label
  line.append(rule, label)
  if (place.text) {
    const text = document.createElement('span')
    text.style.cssText =
      'flex-basis:100%;white-space:pre-wrap;color:var(--ds-text-primary);background:var(--ds-accent-success-bg);padding:4px 8px;border-radius:var(--ds-radius-md)'
    const chars = Array.from(place.text)
    text.textContent =
      chars.length > PLACE_TEXT_CHARS ? `${chars.slice(0, PLACE_TEXT_CHARS).join('')}…` : place.text
    line.append(text)
  }
  return line
}

function blockRange(doc: PmNode, index: number): { from: number; to: number } | null {
  if (index < 0 || index >= doc.childCount) return null
  let from = 0
  for (let i = 0; i < index; i += 1) from += doc.child(i).nodeSize
  return { from, to: from + doc.child(index).nodeSize }
}

export const EditPreview = Extension.create({
  name: 'artifactAssistantEditPreview',
  addProseMirrorPlugins() {
    return [
      new Plugin<PreviewState | null>({
        key: editPreviewKey,
        state: {
          init: () => null,
          apply(transaction, value) {
            const meta = transaction.getMeta(editPreviewKey) as PreviewState | null | undefined
            if (meta !== undefined) return meta
            return transaction.docChanged ? null : value
          },
        },
        props: {
          decorations(state) {
            const value = editPreviewKey.getState(state)
            if (!value) return null
            const decorations: Decoration[] = []
            for (const mark of value.marks) {
              const range = blockRange(state.doc, mark.index)
              if (!range) continue
              const focused = value.focus === mark.index ? `;${FOCUS_STYLE}` : ''
              decorations.push(
                Decoration.node(range.from, range.to, {
                  style: `${MARK_STYLE[mark.kind]}${focused}`,
                }),
              )
            }
            if (value.focus !== null && !value.marks.some((mark) => mark.index === value.focus)) {
              const range = blockRange(state.doc, value.focus)
              if (range)
                decorations.push(Decoration.node(range.from, range.to, { style: FOCUS_STYLE }))
            }
            value.places.forEach((place, order) => {
              const range = place.after < 0 ? { to: 0 } : blockRange(state.doc, place.after)
              if (!range) return
              decorations.push(
                Decoration.widget(range.to, () => placeWidget(place), {
                  side: 1,
                  key: `edit-place-${order}-${place.after}`,
                }),
              )
            })
            return DecorationSet.create(state.doc, decorations)
          },
        },
      }),
    ]
  },
})

function dispatch(editor: Editor, meta: PreviewState | null): void {
  if (editor.isDestroyed) return
  editor.view.dispatch(editor.state.tr.setMeta(editPreviewKey, meta).setMeta('addToHistory', false))
}

export function showEdit(editor: Editor, marks: EditMark[], places: EditPlace[]): void {
  dispatch(editor, { marks, places, focus: null })
}

export function clearEdit(editor: Editor): void {
  if (!editor.isDestroyed && editPreviewKey.getState(editor.state)) dispatch(editor, null)
}

export function editShown(editor: Editor): boolean {
  return !editor.isDestroyed && Boolean(editPreviewKey.getState(editor.state))
}

export function focusEditBlock(editor: Editor, index: number): void {
  if (editor.isDestroyed) return
  const value = editPreviewKey.getState(editor.state)
  if (!value) return
  dispatch(editor, { ...value, focus: index })
  const range = blockRange(editor.state.doc, index)
  if (!range) return
  const dom = editor.view.nodeDOM(range.from)
  if (dom instanceof HTMLElement && typeof dom.scrollIntoView === 'function') {
    const calm =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    dom.scrollIntoView({ block: 'center', behavior: calm ? 'auto' : 'smooth' })
  }
}
