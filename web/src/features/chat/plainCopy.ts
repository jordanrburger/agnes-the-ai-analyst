const TABLE_RULE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/
const TABLE_ROW = /^\s*\|(.*)\|\s*$/

const inline = (line: string) =>
  line
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '$1 ($2)')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/(\*\*|__)(.+?)\1/g, '$2')
    .replace(/(^|[^*\w])\*(?!\s)([^*]+?)\*(?!\w)/g, '$1$2')
    .replace(/`([^`]+)`/g, '$1')

export const plainAnswerText = (markdown: string): string =>
  markdown
    .split('\n')
    .flatMap((line) => {
      if (TABLE_RULE.test(line) && line.includes('-')) return []
      const row = TABLE_ROW.exec(line)
      if (row)
        return [
          (row[1] ?? '')
            .split('|')
            .map((cell) => inline(cell.trim()))
            .join('\t'),
        ]
      if (/^\s*```/.test(line)) return []
      return [inline(line.replace(/^(\s*)#{1,6}\s+/, '$1'))]
    })
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
