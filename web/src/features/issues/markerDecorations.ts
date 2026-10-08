import { markdown, markdownLanguage } from '@codemirror/lang-markdown'
import { HighlightStyle, syntaxHighlighting, syntaxTree } from '@codemirror/language'
import { type EditorState, type Range, StateField, type Text } from '@codemirror/state'
import { Decoration, type DecorationSet, EditorView } from '@codemirror/view'
import { tags } from '@lezer/highlight'
import { UNPARSED_BLOCKS } from './editorEdits'

type SyntaxNode = ReturnType<typeof syntaxTree>['topNode']

const HIDDEN_MARKS = new Set([
  'EmphasisMark',
  'StrikethroughMark',
  'CodeMark',
  'HeaderMark',
  'QuoteMark',
])

const SAFE_PROTOCOL = /^(https?|ircs?|mailto|xmpp)$/i

export function issueMarkdown() {
  return markdown({ base: markdownLanguage, extensions: { remove: UNPARSED_BLOCKS } })
}

const highlightStyle = HighlightStyle.define([
  { tag: tags.strong, fontWeight: '600' },
  { tag: tags.emphasis, fontStyle: 'italic' },
  { tag: tags.strikethrough, textDecoration: 'line-through' },
  { tag: tags.monospace, fontFamily: 'var(--ds-font-mono)', fontSize: '0.92em' },
  { tag: tags.heading, fontWeight: '600', fontSize: 'var(--text-base)' },
  { tag: tags.url, color: 'var(--ds-text-muted)' },
  { tag: tags.quote, color: 'var(--ds-text-secondary)' },
  { tag: tags.list, color: 'var(--ds-text-secondary)' },
  { tag: tags.contentSeparator, color: 'var(--ds-text-muted)' },
])

const linkLook = HighlightStyle.define([
  { tag: tags.link, color: 'var(--ds-primary)', textDecoration: 'underline' },
])

const hiddenMark = Decoration.replace({})
const linkMark = Decoration.mark({ class: linkLook.style([tags.link]) ?? '' })

function selectionTouches(state: EditorState, from: number, to: number) {
  return state.selection.ranges.some((range) => range.from <= to && range.to >= from)
}

function ownerOf(node: SyntaxNode) {
  let owner = node.parent
  if (node.name !== 'QuoteMark') return owner
  while (owner && owner.name !== 'Blockquote') owner = owner.parent
  return owner ?? node.parent
}

function aloneOnLine(doc: Text, line: { from: number; to: number }, from: number, to: number) {
  return !doc.sliceString(line.from, from).trim() && !doc.sliceString(to, line.to).trim()
}

type Hide = (from: number, to: number) => void

function hideFence(state: EditorState, fence: SyntaxNode, hide: Hide) {
  if (selectionTouches(state, fence.from, fence.to)) return
  const doc = state.doc
  const marks: SyntaxNode[] = []
  let info: SyntaxNode | null = null
  for (let child = fence.firstChild; child; child = child.nextSibling) {
    if (child.name === 'CodeMark') marks.push(child)
    else if (child.name === 'CodeInfo') info = child
  }
  const open = marks[0]
  if (!open) return
  const openTo = info ? info.to : open.to
  const openLine = doc.lineAt(open.from)
  let taken = -1
  if (aloneOnLine(doc, openLine, open.from, openTo)) {
    taken = openLine.to < doc.length ? openLine.to + 1 : openLine.to
    hide(openLine.from, taken)
  } else {
    hide(open.from, openTo)
  }
  const close = marks.length > 1 ? marks[marks.length - 1] : undefined
  if (!close) return
  const closeLine = doc.lineAt(close.from)
  if (aloneOnLine(doc, closeLine, close.from, close.to)) {
    const from =
      closeLine.from > 0 && closeLine.from - 1 >= taken ? closeLine.from - 1 : closeLine.from
    hide(from, closeLine.to)
  } else {
    hide(close.from, close.to)
  }
}

function safeDestination(raw: string) {
  const url = raw.startsWith('<') && raw.endsWith('>') ? raw.slice(1, -1) : raw
  if (!url) return false
  const colon = url.indexOf(':')
  const before = (ch: string) => {
    const at = url.indexOf(ch)
    return at !== -1 && colon > at
  }
  return (
    colon === -1 ||
    before('/') ||
    before('?') ||
    before('#') ||
    SAFE_PROTOCOL.test(url.slice(0, colon))
  )
}

function linkParts(state: EditorState, link: SyntaxNode) {
  const marks: SyntaxNode[] = []
  let url: SyntaxNode | null = null
  for (let child = link.firstChild; child; child = child.nextSibling) {
    if (child.name === 'LinkMark') marks.push(child)
    else if (child.name === 'URL') url = child
    else if (child.name === 'LinkLabel') return null
  }
  const [open, closeLabel, openDest, closeDest] = marks
  if (marks.length !== 4 || !open || !closeLabel || !openDest || !closeDest || !url) return null
  if (open.from !== link.from || state.doc.sliceString(openDest.from, openDest.to) !== '(')
    return null
  if (closeLabel.from <= open.to) return null
  if (!safeDestination(state.doc.sliceString(url.from, url.to))) return null
  return { textFrom: open.to, textTo: closeLabel.from }
}

function decorateLink(state: EditorState, link: SyntaxNode, hide: Hide, look: Hide) {
  const parts = linkParts(state, link)
  if (!parts) return
  look(parts.textFrom, parts.textTo)
  if (selectionTouches(state, link.from, link.to)) return
  hide(link.from, parts.textFrom)
  hide(parts.textTo, link.to)
}

export function buildMarkerDecorations(state: EditorState): DecorationSet {
  const ranges: Range<Decoration>[] = []
  const hide: Hide = (from, to) => {
    if (to > from) ranges.push(hiddenMark.range(from, to))
  }
  const look: Hide = (from, to) => {
    ranges.push(linkMark.range(from, to))
  }
  syntaxTree(state).iterate({
    enter: (ref) => {
      if (ref.name === 'Link') {
        decorateLink(state, ref.node, hide, look)
        return
      }
      if (ref.name === 'FencedCode') {
        hideFence(state, ref.node, hide)
        return
      }
      if (!HIDDEN_MARKS.has(ref.name) || ref.to <= ref.from) return
      const owner = ownerOf(ref.node)
      if (owner?.name === 'FencedCode') return
      const from = owner ? owner.from : ref.from
      const to = owner ? owner.to : ref.to
      if (selectionTouches(state, from, to)) return
      hide(ref.from, ref.to)
    },
  })
  return Decoration.set(ranges, true)
}

const markerField = StateField.define<DecorationSet>({
  create: buildMarkerDecorations,
  update: (decorations, tr) => {
    if (tr.docChanged || tr.selection || syntaxTree(tr.state) !== syntaxTree(tr.startState)) {
      return buildMarkerDecorations(tr.state)
    }
    return decorations
  },
  provide: (field) => EditorView.decorations.from(field),
})

export function livePreview() {
  const extensions = [issueMarkdown(), syntaxHighlighting(highlightStyle), markerField]
  return linkLook.module ? [...extensions, EditorView.styleModule.of(linkLook.module)] : extensions
}
