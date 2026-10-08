import { GFM, parser as baseParser } from '@lezer/markdown'

export interface EditorEdit {
  from: number
  to: number
  insert: string
  selFrom: number
  selTo: number
}

export type EditorActionId =
  'bold' | 'italic' | 'code' | 'link' | 'bullet' | 'number' | 'quote' | 'fence'

export interface EditorAction {
  id: EditorActionId
  label: string
  sample: string
  key?: 'b' | 'i' | 'k'
  wrap?: string
  prefix?: string
  ordered?: boolean
  edit: (doc: string, from: number, to: number, action: EditorAction) => EditorEdit
}

export const UNPARSED_BLOCKS = ['SetextHeading', 'IndentedCode']

const issueParser = baseParser.configure([GFM, { remove: UNPARSED_BLOCKS }])

const UNMARKABLE_BLOCKS = new Set(['FencedCode', 'HorizontalRule', 'Table'])

const LINE_PREFIX =
  /^(?:[ \t]*(?:>[ \t]?|(?:[-*+]|\d{1,9}[.)])[ \t]+(?:\[[ xX]\][ \t]+)?))*[ \t]*(?:#{1,6}[ \t]+)?/

const ESCAPE_RE = /[.*+?^${}()|[\]\\]/g

function trimSelection(doc: string, from: number, to: number, re: RegExp = /\s/) {
  while (from < to && re.test(doc.charAt(from))) from++
  while (to > from && re.test(doc.charAt(to - 1))) to--
  return { from, to }
}

function lineIndexAt(doc: string, pos: number) {
  let line = 0
  for (let i = 0; i < pos; i++) if (doc.charCodeAt(i) === 10) line++
  return line
}

export function markableLines(doc: string): boolean[] {
  const lines = doc.split('\n')
  const markable = lines.map(() => true)
  issueParser.parse(doc).iterate({
    enter: (node) => {
      if (!UNMARKABLE_BLOCKS.has(node.name)) return
      const first = lineIndexAt(doc, node.from)
      const last = lineIndexAt(doc, node.to)
      for (let i = first; i <= last; i++) {
        if (node.name !== 'Table' || lines[i]?.includes('|')) markable[i] = false
      }
      return false
    },
  })
  return markable
}

function lineBounds(doc: string, from: number, to: number) {
  const start = from === 0 ? 0 : doc.lastIndexOf('\n', from - 1) + 1
  const end = doc.indexOf('\n', to)
  return { start, end: end < 0 ? doc.length : end }
}

function runBefore(doc: string, at: number, ch: string) {
  let n = 0
  while (at - n > 0 && doc.charAt(at - n - 1) === ch) n++
  return n
}

function runAfter(doc: string, at: number, ch: string) {
  let n = 0
  while (doc.charAt(at + n) === ch) n++
  return n
}

function runCarries(n: number, m: string) {
  return n === m.length || (m.charAt(0) === '*' && n === 3)
}

function wrappedIn(text: string, m: string) {
  const ch = m.charAt(0)
  const n = runAfter(text, 0, ch)
  const ok =
    n === runBefore(text, text.length, ch) &&
    runCarries(n, m) &&
    text.length > 2 * n &&
    !text.slice(n, text.length - n).includes(ch)
  return ok ? n : 0
}

function unwrap(doc: string, from: number, to: number, m: string): EditorEdit | null {
  if (from === to) return null
  const ch = m.charAt(0)
  const k = m.length
  const text = doc.slice(from, to)
  const outside = runBefore(doc, from, ch)
  const after = runAfter(doc, to, ch)
  if (!text.includes(ch) && outside === after && runCarries(outside, m)) {
    return {
      from: from - k,
      to: to + k,
      insert: text,
      selFrom: from - k,
      selTo: from - k + text.length,
    }
  }
  const lead = wrappedIn(text, m)
  return lead && outside === 0 && after === 0 ? unwrap(doc, from + lead, to - lead, m) : null
}

type LinePart = { line: string } | { head: string; text: string; tail: string }

function wrapLines(doc: string, from: number, to: number, m: string): EditorEdit {
  const lineStart = lineBounds(doc, from, from).start
  const midLine = !!doc.slice(lineStart, from).trim()
  const start = midLine ? from : lineStart
  const markable = markableLines(doc)
  const firstLine = lineIndexAt(doc, lineStart)
  const parts: LinePart[] = doc
    .slice(start, to)
    .split('\n')
    .map((line, i) => {
      const prefix = i === 0 && midLine ? '' : (LINE_PREFIX.exec(line)?.[0] ?? '')
      const t = trimSelection(line, prefix.length, line.length)
      if (t.from === t.to || !markable[firstLine + i]) return { line }
      return { head: line.slice(0, t.from), text: line.slice(t.from, t.to), tail: line.slice(t.to) }
    })
  const wrapped = parts.filter((p) => 'text' in p)
  const stripping = wrapped.length > 0 && wrapped.every((p) => wrappedIn(p.text, m) > 0)
  const insert = parts
    .map((p) => {
      if (!('text' in p)) return p.line
      const text = stripping ? p.text.slice(m.length, p.text.length - m.length) : m + p.text + m
      return p.head + text + p.tail
    })
    .join('\n')
  return { from: start, to, insert, selFrom: start, selTo: start + insert.length }
}

function editWrap(doc: string, from: number, to: number, action: EditorAction): EditorEdit {
  const m = action.wrap ?? ''
  const trimmed = trimSelection(doc, from, to)
  if (doc.slice(trimmed.from, trimmed.to).includes('\n')) {
    return wrapLines(doc, trimmed.from, trimmed.to, m)
  }
  const off = unwrap(doc, trimmed.from, trimmed.to, m)
  if (off) return off
  const text = doc.slice(trimmed.from, trimmed.to) || action.sample
  return {
    from: trimmed.from,
    to: trimmed.to,
    insert: m + text + m,
    selFrom: trimmed.from + m.length,
    selTo: trimmed.from + m.length + text.length,
  }
}

function editLink(doc: string, from: number, to: number, action: EditorAction): EditorEdit {
  const trimmed = trimSelection(doc, from, to)
  const label = doc.slice(trimmed.from, trimmed.to) || action.sample
  const at = trimmed.from + label.length + 3
  return {
    from: trimmed.from,
    to: trimmed.to,
    insert: `[${label}](url)`,
    selFrom: at,
    selTo: at + 3,
  }
}

function editFence(doc: string, from: number, to: number, action: EditorAction): EditorEdit {
  const trimmed = trimSelection(doc, from, to, /\n/)
  const text = doc.slice(trimmed.from, trimmed.to) || action.sample
  const lead = trimmed.from === 0 || doc.charAt(trimmed.from - 1) === '\n' ? '' : '\n'
  const trail = trimmed.to >= doc.length || doc.charAt(trimmed.to) === '\n' ? '' : '\n'
  const at = trimmed.from + lead.length + 4
  return {
    from: trimmed.from,
    to: trimmed.to,
    insert: `${lead}\`\`\`\n${text}\n\`\`\`${trail}`,
    selFrom: at,
    selTo: at + text.length,
  }
}

function markFor(action: EditorAction, index: number) {
  return action.ordered ? `${index + 1}. ` : (action.prefix ?? '')
}

function editPrefix(doc: string, from: number, to: number, action: EditorAction): EditorEdit {
  const bounds = lineBounds(doc, from, to)
  const lines = doc.slice(bounds.start, bounds.end).split('\n')
  const pattern = action.ordered
    ? /^\d{1,9}[.)] /
    : new RegExp('^' + (action.prefix ?? '').replace(ESCAPE_RE, '\\$&'))
  const marked = lines.filter((line) => line.trim())
  const stripping = marked.length > 0 && marked.every((line) => pattern.test(line))

  if (!stripping && lines.length === 1 && !lines[0]) {
    const mark = markFor(action, 0)
    return {
      from: bounds.start,
      to: bounds.end,
      insert: mark + action.sample,
      selFrom: bounds.start + mark.length,
      selTo: bounds.start + mark.length + action.sample.length,
    }
  }

  let numbered = 0
  const insert = lines
    .map((line) => {
      if (!line.trim()) return line
      if (stripping) return line.slice(pattern.exec(line)?.[0].length ?? 0)
      return markFor(action, numbered++) + line
    })
    .join('\n')
  const at = bounds.start + insert.length
  return { from: bounds.start, to: bounds.end, insert, selFrom: at, selTo: at }
}

export const EDITOR_ACTIONS: readonly EditorAction[] = [
  { id: 'bold', label: 'Bold', edit: editWrap, wrap: '**', key: 'b', sample: 'bold text' },
  { id: 'italic', label: 'Italic', edit: editWrap, wrap: '*', key: 'i', sample: 'italic text' },
  { id: 'code', label: 'Inline code', edit: editWrap, wrap: '`', sample: 'code' },
  { id: 'link', label: 'Link', edit: editLink, key: 'k', sample: 'link text' },
  { id: 'bullet', label: 'Bullet list', edit: editPrefix, prefix: '- ', sample: 'list item' },
  {
    id: 'number',
    label: 'Numbered list',
    edit: editPrefix,
    prefix: '1. ',
    ordered: true,
    sample: 'list item',
  },
  { id: 'quote', label: 'Quote', edit: editPrefix, prefix: '> ', sample: 'quoted text' },
  { id: 'fence', label: 'Code block', edit: editFence, sample: 'code' },
]

export function editFor(action: EditorAction, doc: string, from: number, to: number): EditorEdit {
  return action.edit(doc, from, to, action)
}
