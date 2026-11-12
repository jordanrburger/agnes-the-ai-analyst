import type { JSONContent } from '@tiptap/core'
import { Link } from '@tiptap/extension-link'
import type { Node as PmNode } from '@tiptap/pm/model'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import { Lexer } from 'marked'
import { EMBED_CHIP_STYLE } from './editorStyle'
import { ESCAPE_MARK } from './resizableImage'

export const EMBED_SUFFIX = '{embed}'
const LINK_RULES = [
  Lexer.rules.inline.gfm.link,
  Lexer.rules.inline.gfm.reflink,
  Lexer.rules.inline.gfm.nolink,
]
let checking = false

function chip(): HTMLElement {
  const el = document.createElement('span')
  el.contentEditable = 'false'
  el.textContent = 'embed'
  el.title = 'Shown as an embed'
  el.style.cssText = EMBED_CHIP_STYLE
  return el
}

function chips(doc: PmNode): DecorationSet {
  const found: Decoration[] = []
  doc.descendants((node, pos) => {
    if (!node.isText) return
    const mark = node.marks.find((m) => m.type.name === 'link' && m.attrs.embed === true)
    if (!mark) return
    const end = pos + node.nodeSize
    const next = doc.resolve(end).nodeAfter
    if (next && mark.isInSet(next.marks)) return
    found.push(Decoration.widget(end, chip, { side: -1, key: 'embed-chip', marks: [] }))
  })
  return DecorationSet.create(doc, found)
}

const chipKey = new PluginKey<DecorationSet>('embedLinkChips')

export const EmbedLink = Link.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      embed: {
        default: false,
        parseHTML: (element: HTMLElement) => element.hasAttribute('data-agnes-embed'),
        renderHTML: (attributes: Record<string, unknown>) =>
          attributes.embed === true ? { 'data-agnes-embed': '' } : {},
      },
    }
  },

  markdownTokenizer: {
    name: 'embedLink',
    level: 'inline',
    start: (src: string) => src.indexOf('['),
    tokenize: (src, _tokens, helpers) => {
      if (checking || !src.startsWith('[')) return undefined
      for (const rule of LINK_RULES) {
        const length = rule.exec(src)?.[0].length ?? 0
        if (!length || !src.startsWith(EMBED_SUFFIX, length)) continue
        const link = src.slice(0, length)
        checking = true
        try {
          const parsed = helpers.inlineTokens(link)
          const only = parsed.length === 1 ? parsed[0] : undefined
          if (only?.type === 'link' && only.raw === link) {
            return { ...only, type: 'link', raw: `${link}${EMBED_SUFFIX}`, embed: true }
          }
        } finally {
          checking = false
        }
      }
      return undefined
    },
  },

  parseMarkdown: (token, helpers) =>
    helpers.applyMark('link', helpers.parseInline(token.tokens || []), {
      href: token.href,
      title: token.title || null,
      embed: token.embed === true,
    }),

  renderMarkdown: (node, h) => {
    const href = node.attrs?.href ?? ''
    const title = node.attrs?.title ?? ''
    const text = h.renderChildren(node)
    const link = title ? `[${text}](${href} "${title}")` : `[${text}](${href})`
    return node.attrs?.embed === true ? `${link}${EMBED_SUFFIX}` : link
  },

  addProseMirrorPlugins() {
    let cache: { doc: PmNode; set: DecorationSet } | null = null
    return [
      ...(this.parent?.() ?? []),
      new Plugin<DecorationSet>({
        key: chipKey,
        props: {
          decorations(state) {
            if (cache?.doc !== state.doc) cache = { doc: state.doc, set: chips(state.doc) }
            return cache.set
          },
        },
      }),
    ]
  },
})

function linked(node: JSONContent | undefined): boolean {
  return node?.type === 'text' && (node.marks ?? []).some((mark) => mark.type === 'link')
}

function lookalike(node: JSONContent): boolean {
  return (
    node.type === 'text' &&
    (node.text ?? '').startsWith(EMBED_SUFFIX) &&
    !(node.marks ?? []).some((mark) => mark.type === 'code' || mark.type === 'link')
  )
}

export function protectEmbedLookalikes(node: JSONContent): JSONContent {
  if (!node.content) return node
  const content = node.content.map((child, index) => {
    if (linked(node.content?.[index - 1]) && lookalike(child)) {
      return { ...child, text: `${ESCAPE_MARK}${(child.text ?? '').slice(1)}` }
    }
    return protectEmbedLookalikes(child)
  })
  return { ...node, content }
}
