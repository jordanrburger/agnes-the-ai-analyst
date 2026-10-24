import { Node } from '@tiptap/core'
import { opaqueRawAt, opaqueStartIndex, type OpaqueKind } from './opaque'

export const OpaqueBlock = Node.create({
  name: 'opaqueBlock',
  group: 'block',
  atom: true,
  selectable: true,
  draggable: false,
  isolating: true,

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
