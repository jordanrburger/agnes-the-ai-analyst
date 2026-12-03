import { Extension } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import { parseFigure } from './diagramSvg'
import type { EditorMode } from './frontMatter'
import { PARAGRAPH_MARGIN, headingStyle } from './typography'
import { currentBrand } from '../../brand'

const MONO = 'var(--ds-font-mono, monospace)'
const BORDER = '1px solid var(--ds-border)'

export const SLIDE_BREAK_STYLE =
  'display:flex;align-items:center;gap:8px;margin:12px 0;user-select:none;color:var(--ds-text-muted);font-size:12px'
export const SLIDE_BREAK_RULE_STYLE = 'flex:1;border-top:2px dashed var(--ds-accent)'
export const EMBED_CHIP_STYLE =
  'display:inline-block;margin-left:.25rem;padding:0 .375rem;border-radius:var(--ds-radius-pill);background:var(--ds-surface-sunken);color:var(--ds-text-muted);font-size:.6875rem;font-weight:600;letter-spacing:.02em;line-height:1.4;vertical-align:middle;user-select:none'
export const EMBED_CHIP_SELECTED_STYLE = `${EMBED_CHIP_STYLE};background:var(--ds-action);color:var(--ds-text-inverse)`

const TIGHT_PARENTS = new Set(['listItem', 'taskItem', 'tableCell', 'tableHeader'])

function isDiagram(node: PmNode): boolean {
  return node.attrs.kind === 'html' && parseFigure(String(node.attrs.raw)) !== null
}

function nodeStyle(
  node: PmNode,
  mode: EditorMode,
  parent: PmNode | null,
  pos: number,
): string | null {
  switch (node.type.name) {
    case 'paragraph':
      return TIGHT_PARENTS.has(parent?.type.name ?? '')
        ? 'margin:0'
        : `margin:0 0 ${PARAGRAPH_MARGIN}`
    case 'heading': {
      const level = Number(node.attrs.level) || 1
      const rule = level === 2 ? `;padding-bottom:.3rem;border-bottom:${BORDER}` : ''
      const muted = level >= 5 ? ';color:var(--ds-text-secondary)' : ''
      return `${headingStyle(level, pos === 0)};font-family:var(--agnes-heading-font)${rule}${muted}`
    }
    case 'bulletList':
      return `list-style:disc;padding-left:1.6rem;margin:0 0 ${PARAGRAPH_MARGIN}`
    case 'orderedList':
      return `list-style:decimal;padding-left:1.6rem;margin:0 0 ${PARAGRAPH_MARGIN}`
    case 'taskList':
      return `list-style:none;padding-left:.4rem;margin:0 0 ${PARAGRAPH_MARGIN}`
    case 'listItem':
      return 'margin:.25rem 0'
    case 'taskItem':
      return 'display:flex;gap:.5rem;align-items:flex-start;margin:.25rem 0'
    case 'blockquote':
      return `margin:0 0 ${PARAGRAPH_MARGIN};padding:.1rem 1.1rem;border-left:4px solid var(--ds-border-strong);color:var(--ds-text-secondary)`
    case 'codeBlock':
      return `margin:0 0 1.3rem;padding:.9rem 1rem;border-radius:var(--ds-radius-md);background:var(--ds-surface-sunken);color:var(--ds-text-primary);border:${BORDER};font-family:${MONO};font-size:.88em;line-height:1.55;overflow-x:auto;white-space:pre`
    case 'horizontalRule':
      return mode === 'slides'
        ? 'border:0;border-top:2px dashed var(--ds-accent);margin:.5rem 0 1.5rem'
        : 'border:0;border-top:1px solid var(--ds-border);margin:2.5rem 0'
    case 'table':
      return 'overflow-x:auto;margin:0 0 1.4rem;font-size:.95em'
    case 'tableHeader':
      return `border:${BORDER};padding:.5rem .75rem;min-width:6rem;background:var(--ds-surface-sunken);font-weight:600;text-align:left;vertical-align:top`
    case 'tableCell':
      return `border:${BORDER};padding:.5rem .75rem;min-width:6rem;vertical-align:top`
    case 'mathInline':
      return 'cursor:pointer'
    case 'mathBlock':
      return 'display:block;margin:0 0 .75rem;overflow-x:auto;text-align:center;cursor:pointer'
    case 'opaqueBlock':
      if (isDiagram(node)) return 'margin:0 0 .75rem;user-select:none'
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

const opaqueCaption = (brand: string): Record<string, string> => ({
  html: `HTML block, kept exactly as written. Edit it with ${brand}.`,
  mermaid: `Diagram, kept exactly as written. Edit it with ${brand}.`,
})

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
              const style = nodeStyle(node, mode, parent, pos)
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
              if (node.type.name === 'opaqueBlock' && !isDiagram(node)) {
                const captions = opaqueCaption(currentBrand().full)
                const text = captions[String(node.attrs.kind)] ?? captions.html ?? ''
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
