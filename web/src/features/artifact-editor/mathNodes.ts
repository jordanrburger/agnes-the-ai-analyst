import { Node } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import { bracketBlockStart, hasTexComment, matchBlock } from './math'
import {
  declinesDisplayInList,
  installMathLexing,
  nextPlaceholderIndex,
  placeholderAt,
} from './mathLexer'
import { renderMath } from './mathView'

installMathLexing()

export type FormulaKind = 'inline' | 'block'

export interface FormulaTarget {
  pos: number
  raw: string
  kind: FormulaKind
}

export interface MathOptions {
  onEdit?: (target: FormulaTarget) => void
}

export const MATH_NODES: ReadonlySet<string> = new Set(['mathInline', 'mathBlock'])

export function insideTableAt(doc: PmNode, pos: number): boolean {
  const $pos = doc.resolve(Math.min(Math.max(pos, 0), doc.content.size))
  for (let depth = $pos.depth; depth > 0; depth -= 1) {
    if ($pos.node(depth).type.name === 'tableCell' || $pos.node(depth).type.name === 'tableHeader')
      return true
  }
  return false
}

const LIST_NODES = new Set(['orderedList', 'bulletList', 'taskList'])

export function insideOrderedAt(doc: PmNode, pos: number): boolean {
  const $pos = doc.resolve(Math.min(Math.max(pos, 0), doc.content.size))
  for (let depth = 1; depth <= $pos.depth; depth += 1) {
    const node = $pos.node(depth)
    if (!LIST_NODES.has(node.type.name)) continue
    let found = node.type.name === 'orderedList'
    node.descendants((child) => {
      if (child.type.name === 'orderedList') found = true
      return !found
    })
    return found
  }
  return false
}

export function blocksNumbering(doc: PmNode, from: number, to: number): boolean {
  const commented = (node: PmNode) => {
    const raw = String(node.attrs.raw ?? '')
    return node.type.name === 'mathBlock' && raw.includes('\n') && hasTexComment(raw)
  }
  let blocked = false
  doc.forEach((child, offset) => {
    if (blocked || offset + child.nodeSize <= from || offset > to) return
    if (commented(child)) blocked = true
    child.descendants((node) => {
      if (commented(node)) blocked = true
      return !blocked
    })
  })
  return blocked
}

export function leafTextOf(node: PmNode): string {
  return MATH_NODES.has(node.type.name) ? String(node.attrs.raw ?? '') : ' '
}

function view(tag: 'span' | 'div', kind: FormulaKind, options: MathOptions) {
  return ({
    node,
    getPos,
    editor,
  }: {
    node: PmNode
    getPos: () => number | undefined
    editor: { isEditable: boolean }
  }) => {
    let current = node
    const dom = document.createElement(tag)
    dom.dataset.math = kind
    dom.contentEditable = 'false'
    dom.tabIndex = 0
    dom.setAttribute('role', 'button')
    const paint = () => {
      const raw = String(current.attrs.raw ?? '')
      renderMath(dom, raw)
      dom.setAttribute('aria-label', `Edit formula: ${raw}`)
    }
    const open = () => {
      const pos = getPos()
      if (!editor.isEditable || pos === undefined || !options.onEdit) return
      options.onEdit({ pos, raw: String(current.attrs.raw ?? ''), kind })
    }
    dom.addEventListener('click', open)
    dom.addEventListener('keydown', (event: Event) => {
      if (!(event instanceof KeyboardEvent)) return
      if (event.key !== 'Enter' && event.key !== ' ') return
      event.preventDefault()
      open()
    })
    paint()
    return {
      dom,
      update: (updated: PmNode) => {
        if (updated.type !== current.type) return false
        current = updated
        paint()
        return true
      },
      ignoreMutation: () => true,
      stopEvent: (event: Event) =>
        event instanceof KeyboardEvent &&
        event.target === dom &&
        (event.key === 'Enter' || event.key === ' '),
    }
  }
}

export const MathInline = Node.create<MathOptions>({
  name: 'mathInline',
  group: 'inline',
  inline: true,
  atom: true,
  selectable: true,
  marks: '_',

  addOptions() {
    return {}
  },

  addAttributes() {
    return { raw: { default: '' } }
  },

  parseHTML() {
    return []
  },

  renderHTML({ node }) {
    return ['span', { 'data-math': 'inline' }, String(node.attrs.raw)]
  },

  renderText: ({ node }) => String(node.attrs.raw ?? ''),

  markdownTokenName: 'mathInline',

  markdownTokenizer: {
    name: 'mathInline',
    level: 'inline',
    start: (src: string) => nextPlaceholderIndex(src),
    tokenize: (src: string) => {
      const found = placeholderAt(src)
      if (!found) return undefined
      return { type: 'mathInline', raw: src.slice(0, found.length), text: found.raw }
    },
  },

  parseMarkdown: (token, helpers) =>
    helpers.createNode('mathInline', { raw: String(token.text ?? '') }),

  renderMarkdown: (node) => String(node.attrs?.raw ?? ''),

  addNodeView() {
    return view('span', 'inline', this.options)
  },
})

export const MathBlock = Node.create<MathOptions>({
  name: 'mathBlock',
  group: 'block',
  atom: true,
  selectable: true,
  draggable: false,
  isolating: true,

  addOptions() {
    return {}
  },

  addAttributes() {
    return { raw: { default: '' } }
  },

  parseHTML() {
    return []
  },

  renderHTML({ node }) {
    return ['div', { 'data-math': 'block' }, String(node.attrs.raw)]
  },

  renderText: ({ node }) => String(node.attrs.raw ?? ''),

  markdownTokenName: 'mathBlock',

  markdownTokenizer: {
    name: 'mathBlock',
    level: 'block',
    start: (src: string) => bracketBlockStart(src),
    tokenize: (src: string) => {
      const found = matchBlock(src)
      if (!found || declinesDisplayInList(found.raw)) return undefined
      return { type: 'mathBlock', raw: found.consumed, text: found.raw }
    },
  },

  parseMarkdown: (token, helpers) =>
    helpers.createNode('mathBlock', { raw: String(token.text ?? '') }),

  renderMarkdown: (node) => String(node.attrs?.raw ?? ''),

  addNodeView() {
    return view('div', 'block', this.options)
  },
})
