export const TABLE_ROW_CAP = 200

export type PreviewBlock =
  | { kind: 'text'; text: string }
  | { kind: 'table'; head: string[]; rows: string[][]; clipped: boolean }

const isDelimiterRow = (line: string) =>
  line.includes('|') && line.includes('-') && /^[\s|:-]+$/.test(line)

export function splitCells(line: string): string[] {
  let s = line.trim()
  if (s.startsWith('|')) s = s.slice(1)
  if (s.endsWith('|')) s = s.slice(0, -1)
  const cells: string[] = []
  let current = ''
  for (let i = 0; i < s.length; i++) {
    const ch = s.charAt(i)
    if (ch === '\\' && s.charAt(i + 1) === '|') {
      current += '|'
      i++
    } else if (ch === '|') {
      cells.push(current.trim())
      current = ''
    } else current += ch
  }
  cells.push(current.trim())
  return cells
}

const padCells = (cells: string[], width: number) =>
  cells.length >= width ? cells : [...cells, ...Array<string>(width - cells.length).fill('')]

export function splitMarkdownTables(text: string): PreviewBlock[] {
  const lines = text.split('\n')
  const blocks: PreviewBlock[] = []
  let buffer: string[] = []
  const flush = () => {
    if (buffer.length) blocks.push({ kind: 'text', text: buffer.join('\n') })
    buffer = []
  }
  let i = 0
  let fence: string | null = null
  while (i < lines.length) {
    const head = lines[i] ?? ''
    const next = lines[i + 1]
    const marker = /^\s*(`{3,}|~{3,})/.exec(head)?.[1]
    if (marker)
      fence = fence === null ? marker.slice(0, 3) : marker.startsWith(fence) ? null : fence
    else if (fence === null && head.includes('|') && next !== undefined && isDelimiterRow(next)) {
      const rows: string[][] = []
      let clipped = false
      let j = i + 2
      while (j < lines.length && (lines[j] ?? '').trim() !== '' && (lines[j] ?? '').includes('|')) {
        if (rows.length < TABLE_ROW_CAP) rows.push(splitCells(lines[j] ?? ''))
        else clipped = true
        j++
      }
      flush()
      const header = splitCells(head)
      blocks.push({
        kind: 'table',
        head: header,
        rows: rows.map((row) => padCells(row, header.length)),
        clipped,
      })
      i = j
      continue
    }
    buffer.push(head)
    i++
  }
  flush()
  return blocks
}
