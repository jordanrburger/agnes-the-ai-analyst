import { withPlainViews } from './genui/plain'

const TABLE_RULE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/
const TABLE_ROW = /^\s*\|(.*)\|\s*$/
const FENCE = /^\s*(```|~~~)/

const prose = (text: string) =>
  text
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '$1 ($2)')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/(\*\*|__)(?=\S)(.+?)(?<=\S)\1/g, '$2')
    .replace(/(^|[^*\w])\*(?=\S)([^*]+?)(?<=\S)\*(?!\w)/g, '$1$2')

const inline = (line: string) =>
  line
    .split(/(`[^`]*`)/)
    .map((part, index) => (index % 2 === 1 ? part.slice(1, -1) : prose(part)))
    .join('')

export const plainAnswerText = (markdown: string): string => {
  let fenced = false
  return withPlainViews(markdown)
    .split('\n')
    .flatMap((line) => {
      if (FENCE.test(line)) {
        fenced = !fenced
        return []
      }
      if (fenced) return [line]
      if (TABLE_RULE.test(line) && line.includes('-')) return []
      const row = TABLE_ROW.exec(line)
      if (row)
        return [
          (row[1] ?? '')
            .split('|')
            .map((cell) => inline(cell.trim()))
            .join('\t'),
        ]
      return [inline(line.replace(/^(\s*)#{1,6}\s+/, '$1').replace(/^\s*>\s?/, ''))]
    })
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}
