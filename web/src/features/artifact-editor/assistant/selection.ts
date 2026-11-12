import { leafTextOf } from '../mathNodes'
import type { Editor } from '@tiptap/core'
import { TextSelection } from '@tiptap/pm/state'
import { serializeContent } from '../document'
import { locateQuote, type QuoteSelector } from '../highlight'
import type { TargetKind } from './proposal'
import { formatNumber } from '../../../patterns/numberFormat'

export const MAX_SELECTION_CHARS = 6000
export const CONTEXT_SIDE_CHARS = 1400
const TOO_LONG = `The selection is too long. Select up to ${formatNumber(MAX_SELECTION_CHARS)} characters.`

export type SelectionReading =
  | { ok: false; reason: string }
  | {
      ok: true
      kind: TargetKind
      from: number
      to: number
      text: string
      markdown: string
      context: string
    }

const BLOCKED: Record<string, string> = {
  image: 'images',
  opaqueBlock: 'HTML or diagram blocks',
  table: 'tables',
  codeBlock: 'code blocks',
}

function trimEnd(markdown: string): string {
  return markdown.replace(/\s+$/, '')
}

export function readSelection(editor: Editor): SelectionReading {
  const selection = editor.state.selection
  if (!(selection instanceof TextSelection) || selection.empty) {
    return { ok: false, reason: 'Select some text in the document first.' }
  }
  return readRange(editor, selection.from, selection.to)
}

export function readRange(editor: Editor, start: number, end: number): SelectionReading {
  const { doc } = editor.state
  let from = start
  let to = end
  const $from = doc.resolve(from)
  const $to = doc.resolve(to)
  if (to - from > MAX_SELECTION_CHARS * 2) return { ok: false, reason: TOO_LONG }
  let blocked: string | null = null
  doc.nodesBetween(from, to, (node) => {
    const name = BLOCKED[node.type.name]
    if (name && !blocked) blocked = name
    return !blocked
  })
  if (blocked) {
    return {
      ok: false,
      reason: `The assistant does not work on ${blocked} yet. Select plain text.`,
    }
  }
  let kind: TargetKind
  if ($from.sameParent($to) && $from.parent.isTextblock) {
    kind = 'inline'
  } else if (
    $from.parent.isTextblock &&
    $to.parent.isTextblock &&
    $from.depth === 1 &&
    $to.depth === 1 &&
    $from.parentOffset === 0 &&
    $to.parentOffset === $to.parent.content.size
  ) {
    kind = 'blocks'
  } else {
    return {
      ok: false,
      reason: 'Select text inside one paragraph, or whole paragraphs from start to end.',
    }
  }
  if (kind === 'inline') {
    const raw = doc.textBetween(from, to, '\n', leafTextOf)
    from += raw.length - raw.trimStart().length
    to -= raw.length - raw.trimEnd().length
    if (from >= to) return { ok: false, reason: 'Select some text in the document first.' }
  }
  const content = doc.slice(from, to, false).content.toJSON() as unknown[]
  const markdown = trimEnd(
    serializeContent(editor, {
      type: 'doc',
      content: kind === 'inline' ? [{ type: 'paragraph', content }] : content,
    } as Parameters<typeof serializeContent>[1]),
  )
  if (!markdown) return { ok: false, reason: 'Select some text in the document first.' }
  if (markdown.length > MAX_SELECTION_CHARS) {
    return { ok: false, reason: TOO_LONG }
  }
  const before = doc.textBetween(Math.max(0, from - CONTEXT_SIDE_CHARS), from, '\n', leafTextOf)
  const after = doc.textBetween(
    to,
    Math.min(doc.content.size, to + CONTEXT_SIDE_CHARS),
    '\n',
    leafTextOf,
  )
  return {
    ok: true,
    kind,
    from,
    to,
    text: doc.textBetween(from, to, '\n', leafTextOf),
    markdown,
    context: `${before}\n[selection]\n${after}`,
  }
}

export type CommentRange = { ok: true; from: number; to: number } | { ok: false; reason: string }

export function commentRange(editor: Editor, selector: QuoteSelector): CommentRange {
  const found = locateQuote(editor.state.doc, selector)
  if (!found) return { ok: false, reason: 'The commented text changed.' }
  const $from = editor.state.doc.resolve(found.from)
  const $to = editor.state.doc.resolve(found.to)
  if ($from.sameParent($to) && $from.parent.isTextblock) {
    return { ok: true, from: found.from, to: found.to }
  }
  if (
    !$from.parent.isTextblock ||
    !$to.parent.isTextblock ||
    $from.depth !== 1 ||
    $to.depth !== 1
  ) {
    return {
      ok: false,
      reason: 'The commented text sits inside a list or table.',
    }
  }
  return { ok: true, from: $from.start(), to: $to.end() }
}

export type CommentTarget =
  | { ok: true; range: { from: number; to: number } | null }
  | { ok: false; reason: string }

export function commentTarget(editor: Editor, quote: QuoteSelector | null): CommentTarget {
  if (!quote)
    return readSelection(editor).ok ? { ok: true, range: null } : { ok: false, reason: '' }
  const located = commentRange(editor, quote)
  if (located.ok) return { ok: true, range: { from: located.from, to: located.to } }
  return readSelection(editor).ok ? { ok: true, range: null } : located
}
