import { OrderedList } from '@tiptap/extension-list'

const ITEM = /^(\s*)(\d+|[ivxlcdmIVXLCDM]+|[a-zA-Z]{1,2})([.)])\s+/

export function alignOrderedContinuations(src: string): string {
  const lines = src.split('\n')
  if (!ITEM.test(lines[0] ?? '')) return src
  const out: string[] = []
  let contentIndent = 0
  let sawBlank = false
  for (let at = 0; at < lines.length; at += 1) {
    const line = lines[at] ?? ''
    const item = ITEM.exec(line)
    if (item) {
      contentIndent = (item[1]?.length ?? 0) + (item[2]?.length ?? 0) + 2
      sawBlank = false
      out.push(line)
      continue
    }
    if (line.trim() === '') {
      sawBlank = true
      out.push(line)
      continue
    }
    const lead = line.length - line.trimStart().length
    if (lead === 0 && sawBlank) {
      out.push(...lines.slice(at))
      break
    }
    out.push(lead >= contentIndent ? line.slice(1) : line)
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
