import type { JSONContent } from '@tiptap/core'
import { Link } from '@tiptap/extension-link'
import type { Node as PmNode } from '@tiptap/pm/model'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import { Lexer } from 'marked'
import { EMBED_CHIP_SELECTED_STYLE, EMBED_CHIP_STYLE } from './editorStyle'
import { ESCAPE_MARK } from './resizableImage'

export const EMBED_SUFFIX = '{embed}'
const LINK_RULES = [
  Lexer.rules.inline.gfm.link,
  Lexer.rules.inline.gfm.reflink,
  Lexer.rules.inline.gfm.nolink,
]
let checking = false

function chip(selected: boolean): HTMLElement {
  const el = document.createElement('span')
  el.contentEditable = 'false'
  el.textContent = 'EMBED'
  el.title = 'Shown as an embed'
  el.dataset.selected = String(selected)
  el.style.cssText = selected ? EMBED_CHIP_SELECTED_STYLE : EMBED_CHIP_STYLE
  return el
}

interface EmbedRange {
  start: number
  end: number
}

function embedRanges(doc: PmNode): EmbedRange[] {
  const found: EmbedRange[] = []
  let start = 0
  doc.descendants((node, pos) => {
    if (!node.isText) return
    const mark = node.marks.find((m) => m.type.name === 'link' && m.attrs.embed === true)
    if (!mark) return
    const before = doc.resolve(pos).nodeBefore
    if (!before || !mark.isInSet(before.marks)) start = pos
    const end = pos + node.nodeSize
    const next = doc.resolve(end).nodeAfter
    if (next && mark.isInSet(next.marks)) return
    found.push({ start, end })
  })
  return found
}

function touches(range: EmbedRange, from: number, to: number): boolean {
  return from <= range.end && to >= range.start
}

function chips(doc: PmNode, ranges: EmbedRange[], from: number, to: number): DecorationSet {
  return DecorationSet.create(
    doc,
    ranges.map((range) => {
      const selected = touches(range, from, to)
      return Decoration.widget(range.end, () => chip(selected), {
        side: -1,
        key: selected ? 'embed-chip-selected' : 'embed-chip',
        marks: [],
      })
    }),
  )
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
        const candidate = rule.exec(src)?.[0]
        if (!candidate) continue
        checking = true
        try {
          const first = helpers.inlineTokens(candidate)[0]
          const raw = first?.type === 'link' ? first.raw : undefined
          if (raw && src.startsWith(EMBED_SUFFIX, raw.length)) {
            return { ...first, type: 'link', raw: `${raw}${EMBED_SUFFIX}`, embed: true }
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
    let ranges: { doc: PmNode; found: EmbedRange[] } | null = null
    let cache: { doc: PmNode; picked: string; set: DecorationSet } | null = null
    return [
      ...(this.parent?.() ?? []),
      new Plugin<DecorationSet>({
        key: chipKey,
        props: {
          decorations(state) {
            if (ranges?.doc !== state.doc)
              ranges = { doc: state.doc, found: embedRanges(state.doc) }
            const { from, to } = state.selection
            const picked = ranges.found.map((range) => (touches(range, from, to) ? 1 : 0)).join('')
            if (cache?.doc !== state.doc || cache.picked !== picked) {
              cache = { doc: state.doc, picked, set: chips(state.doc, ranges.found, from, to) }
            }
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
