import { OrderedList } from '@tiptap/extension-list'

const MASK = '\uE0AF'
const ITEM = /^(\s*)(\d+|[ivxlcdmIVXLCDM]+|[a-zA-Z]{1,2})([.)])\s+/

function columnsOf(whitespace: string, from: number): number {
  let column = from
  for (const c of whitespace) column += c === '\t' ? 4 - (column % 4) : 1
  return column - from
}

function dropColumns(line: string, count: number): string {
  let column = 0
  let at = 0
  let spill = ''
  while (column < count && (line[at] === ' ' || line[at] === '\t')) {
    const width = line[at] === '\t' ? 4 - (column % 4) : 1
    if (column + width > count) spill = ' '.repeat(column + width - count)
    column += width
    at += 1
  }
  return spill + line.slice(at)
}

function nextFence(open: string, text: string): string {
  if (!open) {
    const opening = /^(`{3,}[^`]*|~{3,}.*)$/.exec(text)
    return opening ? (text.match(/^[`~]+/)?.[0] ?? '') : ''
  }
  const closing = /^([`~]+)$/.exec(text)?.[1] ?? ''
  return closing[0] === open[0] && closing.length >= open.length ? '' : open
}

function unmask(value: unknown): unknown {
  if (typeof value === 'string') return value.split(MASK).join('')
  if (Array.isArray(value)) return value.map(unmask)
  if (value && typeof value === 'object')
    return Object.fromEntries(Object.entries(value).map(([key, entry]) => [key, unmask(entry)]))
  return value
}

export function alignOrderedContinuations(src: string): string {
  const lines = src.split('\n')
  const first = ITEM.exec(lines[0] ?? '')
  if (src.includes(MASK) || !first || /\t/.test(first[1] ?? '') || (first[1]?.length ?? 0) >= 4) return src
  const out: string[] = []
  let marked = 0
  let content = 0
  let sawBlank = false
  let fence = ''
  for (let at = 0; at < lines.length; at += 1) {
    const line = lines[at] ?? ''
    const item = fence ? null : ITEM.exec(line)
    if (item) {
      const indent = item[1] ?? ''
      const afterMarker = indent.length + (item[2]?.length ?? 0) + 1
      const indentColumns = columnsOf(indent, 0)
      const markerColumns = indentColumns + (item[2]?.length ?? 0) + 1
      const padding = columnsOf(item[0].slice(afterMarker), markerColumns)
      marked = afterMarker
      content = markerColumns + (padding > 4 || line.length === item[0].length ? 1 : padding)
      sawBlank = false
      out.push(line)
      continue
    }
    if (line.trim() === '') {
      sawBlank = true
      out.push(line)
      continue
    }
    const leading = /^[ \t]*/.exec(line)?.[0] ?? ''
    if (leading.length === 0 && sawBlank) {
      out.push(...lines.slice(at))
      break
    }
    const aligned = columnsOf(leading, 0) >= content
    const inner = aligned ? dropColumns(line, content) : line
    const pushed = aligned ? ' '.repeat(marked) + inner : line
    out.push(fence && ITEM.test(pushed) ? pushed.replace(/^\s*/, (lead) => lead + MASK) : pushed)
    fence = nextFence(fence, inner.trim())
  }
  return out.join('\n')
}

const baseTokenizer = OrderedList.config.markdownTokenizer

export const MarkdownOrderedList = OrderedList.extend({
  markdownTokenizer: baseTokenizer && {
    ...baseTokenizer,
    tokenize(src, tokens, lexer) {
      const token = baseTokenizer.tokenize(alignOrderedContinuations(src), tokens, lexer)
      if (!token) return token
      const count = String(token.raw ?? '').split('\n').length
      return { ...(unmask(token) as object), raw: src.split('\n', count).join('\n') }
    },
  },
})
