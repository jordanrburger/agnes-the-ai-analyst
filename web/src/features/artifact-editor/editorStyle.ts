import { Extension } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import type { EditorMode } from './frontMatter'

const MONO = 'var(--ds-font-mono, monospace)'
const BORDER = '1px solid var(--ds-border)'
const HEADING = {
  1: 'font-size:1.875rem;line-height:1.25;font-weight:700;margin:1.5rem 0 .75rem',
  2: 'font-size:1.5rem;line-height:1.3;font-weight:650;margin:1.5rem 0 .5rem',
  3: 'font-size:1.25rem;line-height:1.35;font-weight:600;margin:1.25rem 0 .5rem',
  4: 'font-size:1.0625rem;line-height:1.4;font-weight:600;margin:1rem 0 .5rem',
  5: 'font-size:1rem;line-height:1.4;font-weight:600;margin:1rem 0 .5rem',
  6: 'font-size:.9375rem;line-height:1.4;font-weight:600;margin:1rem 0 .5rem',
} as const

const TIGHT_PARENTS = new Set(['listItem', 'taskItem', 'tableCell', 'tableHeader'])

function nodeStyle(node: PmNode, mode: EditorMode, parent: PmNode | null): string | null {
  switch (node.type.name) {
    case 'paragraph':
      return TIGHT_PARENTS.has(parent?.type.name ?? '')
        ? 'margin:0;line-height:1.65'
        : 'margin:0 0 .75rem;line-height:1.65'
    case 'heading':
      return HEADING[(node.attrs.level as keyof typeof HEADING) ?? 1] ?? HEADING[3]
    case 'bulletList':
      return 'list-style:disc;padding-left:1.5rem;margin:0 0 .75rem'
    case 'orderedList':
      return 'list-style:decimal;padding-left:1.5rem;margin:0 0 .75rem'
    case 'taskList':
      return 'list-style:none;padding-left:0;margin:0 0 .75rem'
    case 'listItem':
      return 'margin:.125rem 0'
    case 'taskItem':
      return 'display:flex;gap:.5rem;align-items:flex-start;margin:.125rem 0'
    case 'blockquote':
      return 'margin:0 0 .75rem;padding:.125rem 0 .125rem 1rem;border-left:3px solid var(--ds-border-strong);color:var(--ds-text-secondary)'
    case 'codeBlock':
      return `margin:0 0 .75rem;padding:.75rem 1rem;border-radius:var(--ds-radius-md);background:var(--ds-surface-sunken);color:var(--ds-text-primary);border:${BORDER};font-family:${MONO};font-size:.875rem;overflow-x:auto;white-space:pre`
    case 'horizontalRule':
      return mode === 'slides'
        ? 'border:0;border-top:2px dashed var(--ds-primary);margin:.5rem 0 1.5rem'
        : 'border:0;border-top:1px solid var(--ds-border);margin:1.5rem 0'
    case 'table':
      return 'overflow-x:auto;margin:0 0 .75rem'
    case 'tableHeader':
      return `border:${BORDER};padding:.375rem .625rem;background:var(--ds-surface-sunken);font-weight:600;text-align:left;vertical-align:top`
    case 'tableCell':
      return `border:${BORDER};padding:.375rem .625rem;vertical-align:top`
    case 'opaqueBlock':
      return `margin:0 0 .75rem;padding:.625rem .875rem;border-radius:var(--ds-radius-md);background:var(--ds-surface-sunken);font-family:${MONO};font-size:.8125rem;white-space:pre-wrap;overflow-wrap:anywhere;color:var(--ds-text-secondary);user-select:none`
    default:
      return null
  }
}

const MARK_STYLE: Record<string, string> = {
  link: 'color:var(--ds-text-link);text-decoration:underline',
  code: `font-family:${MONO};font-size:.9em;background:var(--ds-surface-sunken);color:var(--ds-text-primary);border:${BORDER};padding:.0625rem .25rem;border-radius:var(--ds-radius-sm)`,
}

function caption(text: string): () => HTMLElement {
  return () => {
    const el = document.createElement('div')
    el.contentEditable = 'false'
    el.textContent = text
    el.style.cssText =
      'font-size:.75rem;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:var(--ds-text-muted);margin:.5rem 0 .25rem;user-select:none'
    return el
  }
}

const OPAQUE_CAPTION: Record<string, string> = {
  html: 'HTML block, kept exactly as written. Edit it with Agnes.',
  mermaid: 'Diagram, kept exactly as written. Edit it with Agnes.',
}

export const editorStyleKey = new PluginKey('artifactEditorStyle')

export const EditorStyle = Extension.create<{ getMode: () => EditorMode }>({
  name: 'editorStyle',

  addOptions() {
    return { getMode: () => 'document' as EditorMode }
  },

  addProseMirrorPlugins() {
    const getMode = this.options.getMode
    let cache: { doc: PmNode; mode: EditorMode; set: DecorationSet } | null = null
    return [
      new Plugin({
        key: editorStyleKey,
        props: {
          decorations(state) {
            const mode = getMode()
            if (cache && cache.doc === state.doc && cache.mode === mode) return cache.set
            const decorations: Decoration[] = []
            state.doc.descendants((node, pos, parent) => {
              const style = nodeStyle(node, mode, parent)
              if (style) {
                decorations.push(Decoration.node(pos, pos + node.nodeSize, { style }))
              }
              if (node.isText) {
                for (const mark of node.marks) {
                  const markStyle = MARK_STYLE[mark.type.name]
                  if (markStyle) {
                    decorations.push(
                      Decoration.inline(pos, pos + node.nodeSize, { style: markStyle }),
                    )
                  }
                }
              }
              if (node.type.name === 'horizontalRule' && mode === 'slides') {
                decorations.push(
                  Decoration.widget(pos, caption('Page break'), { side: -1, key: `pb-${mode}` }),
                )
              }
              if (node.type.name === 'opaqueBlock') {
                const text = OPAQUE_CAPTION[String(node.attrs.kind)] ?? OPAQUE_CAPTION.html ?? ''
                decorations.push(
                  Decoration.widget(pos, caption(text), { side: -1, key: `op-${text}` }),
                )
              }
              return true
            })
            const set = DecorationSet.create(state.doc, decorations)
            cache = { doc: state.doc, mode, set }
            return set
          },
        },
      }),
    ]
  },
})
