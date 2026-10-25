import { Node } from '@tiptap/core'
import { parseFigure, type DiagramFigure } from './diagramSvg'
import { opaqueRawAt, opaqueStartIndex, type OpaqueKind } from './opaque'

const FRAME =
  'margin:0;padding:8px;border-radius:var(--ds-radius-md);background:var(--ds-surface-sunken)'
const CAPTION =
  'margin:0 0 6px;font-family:inherit;font-weight:600;color:var(--ds-text-primary);overflow-wrap:anywhere'
const PICTURE =
  'display:block;width:100%;max-width:100%;height:auto;background:#ffffff;border-radius:var(--ds-radius-md)'

function diagramView(figure: DiagramFigure, raw: string): HTMLElement {
  const root = document.createElement('div')
  root.dataset.agnesDiagram = '1'
  root.tabIndex = 0
  root.setAttribute('role', 'figure')
  root.setAttribute('aria-label', figure.caption)
  root.style.cssText = FRAME
  const caption = document.createElement('p')
  caption.style.cssText = CAPTION
  caption.textContent = figure.caption
  const image = document.createElement('img')
  image.src = figure.src
  image.alt = figure.caption
  image.draggable = false
  image.style.cssText = PICTURE
  const source = document.createElement('details')
  source.dataset.coverSkip = 'true'
  const summary = document.createElement('summary')
  summary.textContent = 'View source'
  summary.style.cssText = 'cursor:pointer;font-size:12px;color:var(--ds-text-muted);margin-top:6px'
  const code = document.createElement('pre')
  code.style.cssText = 'white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px'
  code.textContent = raw
  source.append(summary, code)
  root.append(caption, image, source)
  return root
}

export const OpaqueBlock = Node.create({
  name: 'opaqueBlock',
  group: 'block',
  atom: true,
  selectable: true,
  draggable: false,
  isolating: true,

  addNodeView() {
    return ({ node }) => {
      const raw = String(node.attrs.raw)
      const figure = node.attrs.kind === 'html' ? parseFigure(raw) : null
      if (figure === null) {
        const pre = document.createElement('pre')
        pre.dataset.opaque = String(node.attrs.kind)
        pre.textContent = raw
        return { dom: pre }
      }
      return {
        dom: diagramView(figure, raw),
        stopEvent: (event: Event) =>
          event.target instanceof Element && event.target.closest('details') !== null,
        ignoreMutation: () => true,
      }
    }
  },

  addAttributes() {
    return {
      raw: { default: '' },
      kind: { default: 'html' },
    }
  },

  parseHTML() {
    return []
  },

  renderHTML({ node }) {
    return ['pre', { 'data-opaque': String(node.attrs.kind) }, String(node.attrs.raw)]
  },

  markdownTokenName: 'opaqueBlock',

  markdownTokenizer: {
    name: 'opaqueBlock',
    level: 'block',
    start: (src: string) => opaqueStartIndex(src),
    tokenize: (src: string) => {
      const found = opaqueRawAt(src)
      if (!found) return undefined
      return {
        type: 'opaqueBlock',
        raw: found.raw,
        text: found.raw.replace(/\n+$/, ''),
        kind: found.kind,
      }
    },
  },

  parseMarkdown: (token, helpers) =>
    helpers.createNode('opaqueBlock', {
      raw: String(token.text ?? ''),
      kind: token.kind as OpaqueKind,
    }),

  renderMarkdown: (node) => String(node.attrs?.raw ?? ''),
})
