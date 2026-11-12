import type { JSONContent } from '@tiptap/core'
import { Link } from '@tiptap/extension-link'
import type { Node as PmNode } from '@tiptap/pm/model'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import { ESCAPE_MARK } from './resizableImage'

export const EMBED_SUFFIX = '{embed}'
const SUFFIX_AFTER_LINK = /[)\]]\{embed\}/
const MAX_LINK_CHARS = 8192
const CHIP_STYLE =
  'display:inline-block;margin-left:.25rem;padding:0 .375rem;border-radius:var(--ds-radius-pill);background:var(--ds-surface-sunken);color:var(--ds-text-muted);font-size:.6875rem;font-weight:600;line-height:1.4;vertical-align:middle;user-select:none'

function chip(): HTMLElement {
  const el = document.createElement('span')
  el.contentEditable = 'false'
  el.textContent = 'embed'
  el.title = 'Shown as an embed'
  el.style.cssText = CHIP_STYLE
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
      if (!src.startsWith('[')) return undefined
      const found = SUFFIX_AFTER_LINK.exec(src)
      if (!found || found.index >= MAX_LINK_CHARS) return undefined
      const link = src.slice(0, found.index + 1)
      const parsed = helpers.inlineTokens(link)
      const only = parsed.length === 1 ? parsed[0] : undefined
      if (!only || only.type !== 'link' || only.raw !== link) return undefined
      return { ...only, type: 'link', raw: `${link}${EMBED_SUFFIX}`, embed: true }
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
