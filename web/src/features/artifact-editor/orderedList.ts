import { OrderedList } from '@tiptap/extension-list'

const ITEM = /^(\s*)(\d+|[ivxlcdmIVXLCDM]+|[a-zA-Z]{1,2})([.)])\s+/

function expand(whitespace: string, from: number): string {
  let column = from
  for (const c of whitespace) column += c === '\t' ? 4 - (column % 4) : 1
  return ' '.repeat(column - from)
}

export function alignOrderedContinuations(src: string): string {
  const lines = src.split('\n')
  if (!ITEM.test(lines[0] ?? '')) return src
  const out: string[] = []
  let marked = 0
  let content = 0
  let sawBlank = false
  for (let at = 0; at < lines.length; at += 1) {
    const line = lines[at] ?? ''
    const item = ITEM.exec(line)
    if (item) {
      const indent = item[1] ?? ''
      if (indent.includes('\t') || indent.length >= 4) return src
      marked = indent.length + (item[2]?.length ?? 0) + 1
      const gap = item[0].slice(marked)
      const padding = expand(gap, marked).length
      content = marked + (padding > 4 || line.length === item[0].length ? 1 : padding)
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
    const columns = expand(leading, 0).length
    out.push(
      columns >= content
        ? ' '.repeat(marked) + ' '.repeat(columns - content) + line.slice(leading.length)
        : line,
    )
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
      return { ...token, raw: src.split('\n', count).join('\n') }
    },
  },
})
