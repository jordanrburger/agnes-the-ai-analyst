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

function unmask(value: unknown): void {
  if (Array.isArray(value)) {
    value.forEach(unmask)
    return
  }
  if (!value || typeof value !== 'object') return
  const record = value as Record<string, unknown>
  for (const key of Object.keys(record)) {
    const entry = record[key]
    if (typeof entry === 'string') record[key] = entry.split(MASK).join('')
    else unmask(entry)
  }
}

export function alignOrderedContinuations(src: string): string {
  const lines = src.split('\n')
  const first = ITEM.exec(lines[0] ?? '')
  if (src.includes(MASK) || !first || /\t/.test(first[1] ?? '') || (first[1]?.length ?? 0) >= 4)
    return src
  const out: string[] = []
  let marked = 0
  let content = 0
  let sawBlank = false
  let fence = ''
  for (let at = 0; at < lines.length; at += 1) {
    const line = lines[at] ?? ''
    const lineColumns = columnsOf(/^[ \t]*/.exec(line)?.[0] ?? '', 0)
    if (fence && line.trim() !== '' && lineColumns < content) fence = ''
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
    const relative = columnsOf(/^[ \t]*/.exec(inner)?.[0] ?? '', 0)
    if (relative < 4 || fence) fence = nextFence(fence, inner.trim())
  }
  return out.join('\n')
}

const baseTokenizer = OrderedList.config.markdownTokenizer

export const MarkdownOrderedList = OrderedList.extend({
  markdownTokenizer: baseTokenizer && {
    ...baseTokenizer,
    tokenize(src, tokens, lexer) {
      const aligned = alignOrderedContinuations(src)
      const token = baseTokenizer.tokenize(aligned, tokens, lexer)
      if (!token) return token
      if (!src.includes(MASK) && aligned.includes(MASK)) unmask(token)
      const count = String(token.raw ?? '').split('\n').length
      return { ...token, raw: src.split('\n', count).join('\n') }
    },
  },
})
