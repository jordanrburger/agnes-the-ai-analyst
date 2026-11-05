import { Extension, type Editor } from '@tiptap/core'
import { Plugin, PluginKey, type EditorState } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'

export interface SlashMatch {
  from: number
  to: number
  query: string
}

interface SlashState {
  match: SlashMatch | null
  dismissed: number | null
  plus: number | null
}

type SlashMeta = { dismiss: number } | { plus: number }

export const slashKey = new PluginKey<SlashState>('slashMenu')

export interface SlashStorage {
  onKey: ((key: string) => boolean) | null
  onLink: (() => void) | null
}

export const SLASH_HINT = 'Type / for headings, lists, tables and images'

const TRIGGER = /(?:^|\s)\/([\p{L}\p{N}-]{0,24})$/u

export function findSlash(state: EditorState): SlashMatch | null {
  const { selection } = state
  if (!selection.empty) return null
  const $from = selection.$from
  const parent = $from.parent
  if (!parent.isTextblock || parent.type.spec.code) return null
  const before = parent.textBetween(0, $from.parentOffset, undefined, '￼')
  const found = TRIGGER.exec(before)
  if (!found) return null
  const query = found[1] ?? ''
  return { from: $from.pos - query.length - 1, to: $from.pos, query }
}

export function slashMatch(state: EditorState): SlashMatch | null {
  return slashKey.getState(state)?.match ?? null
}

export function openedByPlus(state: EditorState): boolean {
  const slash = slashKey.getState(state)
  return !!slash?.match && slash.plus === slash.match.from
}

export function openSlash(editor: Editor) {
  const { from, to } = editor.state.selection
  editor.view.dispatch(editor.state.tr.insertText('/', from, to).setMeta(slashKey, { plus: from }))
  editor.view.focus()
}

function hint(): HTMLElement {
  const el = document.createElement('span')
  el.textContent = SLASH_HINT
  el.setAttribute('aria-hidden', 'true')
  el.contentEditable = 'false'
  el.style.cssText =
    'position:absolute;pointer-events:none;user-select:none;white-space:nowrap;color:var(--ds-text-muted)'
  return el
}

function hintAt(state: EditorState, editor: Editor): DecorationSet | null {
  if (!editor.isEditable || !editor.isFocused || editor.isEmpty) return null
  const { selection } = state
  const $from = selection.$from
  if (!selection.empty || $from.depth !== 1) return null
  if ($from.parent.type.name !== 'paragraph' || $from.parent.content.size !== 0) return null
  return DecorationSet.create(state.doc, [
    Decoration.widget($from.pos, hint, { key: 'slash-hint', side: 1 }),
  ])
}

export const SlashMenu = Extension.create<object, SlashStorage>({
  name: 'slashMenu',
  addStorage() {
    return { onKey: null, onLink: null }
  },
  addKeyboardShortcuts() {
    return {
      'Mod-k': () => {
        if (!this.storage.onLink || !this.editor.isEditable) return false
        this.storage.onLink()
        return true
      },
    }
  },
  addProseMirrorPlugins() {
    const storage = this.storage
    const editor = this.editor
    return [
      new Plugin<SlashState>({
        key: slashKey,
        state: {
          init: () => ({ match: null, dismissed: null, plus: null }),
          apply(tr, prev, _old, next) {
            const meta = tr.getMeta(slashKey) as SlashMeta | undefined
            const found = editor.isEditable ? findSlash(next) : null
            const kept = (pos: number | null) => (pos === null ? null : tr.mapping.map(pos))
            const dismissed =
              meta && 'dismiss' in meta ? meta.dismiss : found ? kept(prev.dismissed) : null
            const plus = meta && 'plus' in meta ? meta.plus : found ? kept(prev.plus) : null
            if (!found || found.from === dismissed) return { match: null, dismissed, plus: null }
            return { match: found, dismissed: null, plus }
          },
        },
        props: {
          decorations: (state) => hintAt(state, editor),
          handleKeyDown(view, event) {
            const state = slashKey.getState(view.state)
            if (!state?.match) return false
            if (event.key === 'Escape') {
              event.stopPropagation()
              const { match, plus } = state
              const tr = view.state.tr
              if (plus === match.from && match.query === '') tr.delete(match.from, match.to)
              else tr.setMeta(slashKey, { dismiss: match.from })
              view.dispatch(tr)
              return true
            }
            return storage.onKey?.(event.key) ?? false
          },
        },
      }),
    ]
  },
})
